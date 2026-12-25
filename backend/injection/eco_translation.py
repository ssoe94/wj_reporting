"""Korean read model for ECO notes, using the deployed factory translator.

One worker job per (ECO, exact source, prompt) serves identical header and
detail notes. Only the server's accepted result is a translation cache. No
translated text is written to an ECO, its audit trail, or a quality report.
"""
from datetime import timedelta
import logging
import re

from django.core.cache import cache
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ai_core.models import AiJob
from quality.action_result_translation import (
    MAX_SOURCE_LENGTH, MODEL_ID, PROMPT_VERSION, SCHEMA_VERSION, SHANGHAI_TZ,
    needs_translation, next_daily_retry, source_sha256, validate_candidate,
)
from .models import EcoDetail, EngineeringChangeOrder

logger = logging.getLogger(__name__)
TRIGGER = AiJob.ECO_TRANSLATION_TRIGGER
HEADER_FIELDS = ('change_details', 'change_reason', 'storage_action', 'applicable_work_order', 'note')
ACTIVE = (AiJob.STATUS_PENDING, AiJob.STATUS_CLAIMED, AiJob.STATUS_RUNNING)
CURSOR = 'eco-ko-scan-v1'
BATCH = 8


def _orders():
    details = EcoDetail.objects.only('eco_header_id', 'change_details').order_by('pk')
    return EngineeringChangeOrder.objects.only('id', *HEADER_FIELDS).prefetch_related(
        Prefetch('details', queryset=details)
    )


def _texts(eco):
    for field in HEADER_FIELDS:
        yield getattr(eco, field)
    for row in eco.details.all():
        yield row.change_details


def _sources(eco):
    return dict.fromkeys(text for text in _texts(eco) if needs_translation(text) and len(text) <= MAX_SOURCE_LENGTH)


def _jobs():
    return AiJob.objects.filter(
        job_type=AiJob.JOB_TYPE_QUALITY_TRANSLATION, scope__trigger=TRIGGER,
        scope__model_id=MODEL_ID, scope__prompt_version=PROMPT_VERSION, created_by__isnull=True,
    )


def _latest(ids, digests=None):
    latest = {}
    if ids:
        jobs = _jobs().filter(scope__eco_id__in=ids)
        if digests is not None:
            jobs = jobs.filter(scope__source_sha256__in=digests)
        jobs = jobs.only('scope', 'status', 'result_payload', 'completed_at', 'model_name', 'updated_at')
        for job in jobs.order_by('-pk').iterator(chunk_size=100):
            latest.setdefault((job.scope['eco_id'], job.scope['source_sha256']), job)
    return latest


def _accepted(job):
    return (job.status == AiJob.STATUS_COMPLETED and job.result_payload.get('accepted_translation') is True
            and job.result_payload.get('source_sha256') == job.scope['source_sha256']
            and job.result_payload.get('translation') and job.completed_at)


def _eligible(job, now, manual=False):
    if not job:
        return True
    if job.status in ACTIVE or _accepted(job):
        return False
    if manual:
        return now >= job.updated_at + timedelta(minutes=1)
    # Failed generations have one automatic retry on the next Shanghai day.
    return job.scope.get('attempt', 1) < 2 and now >= next_daily_retry(job.updated_at)


@transaction.atomic
def enqueue(eco_id, *, reason='source_change', limit=BATCH, now=None):
    eco = _orders().select_for_update().filter(pk=eco_id).first()
    if not eco:
        return 0
    sources = _sources(eco)
    if not sources:
        return 0
    now = now or timezone.now()
    latest = _latest([eco.pk], {source_sha256(text) for text in sources})
    jobs = []
    for text in sources:
        digest = source_sha256(text)
        prior = latest.get((eco.pk, digest))
        if (prior and prior.status == AiJob.STATUS_PENDING and reason == 'manual'
                and prior.scope.get('enqueue_reason') == 'daily_catch_up'):
            # Only promote unclaimed work. Keep the immutable source snapshot.
            _jobs().filter(pk=prior.pk, status=AiJob.STATUS_PENDING).update(
                scope={**prior.scope, 'enqueue_reason': 'manual'},
                input_payload={**prior.input_payload, 'enqueue_reason': 'manual'},
            )
        if not _eligible(prior, now, manual=reason == 'manual'):
            continue
        scope = {
            'eco_id': eco.pk, 'trigger': TRIGGER, 'model_id': MODEL_ID,
            'prompt_version': PROMPT_VERSION, 'language': 'ko', 'source_sha256': digest,
            'enqueue_reason': reason, 'attempt': 1 + (prior.scope.get('attempt', 1) if prior else 0),
        }
        jobs.append(AiJob(
            job_type=AiJob.JOB_TYPE_QUALITY_TRANSLATION, scope=scope,
            input_payload={**scope, 'schema_version': SCHEMA_VERSION, 'source_text': text},
        ))
        if len(jobs) >= limit:
            break
    AiJob.objects.bulk_create(jobs)
    return len(jobs)


def enqueue_after_commit(eco_id):
    try:
        enqueue(eco_id)
    except Exception:
        # A worker outage or queue error must not undo a saved ECO.
        logger.exception('Could not queue translations for ECO %s', eco_id)


def catch_up(now=None):
    """Small rotating historical sweep. The cursor is expendable, never authoritative."""
    now = now or timezone.now()
    if now.astimezone(SHANGHAI_TZ).hour < 6:
        return 0
    room = BATCH - _jobs().filter(status__in=ACTIVE).count()
    if room <= 0:
        return 0
    orders = _orders().order_by('-pk')
    before = cache.get(CURSOR)
    if before:
        orders = orders.filter(pk__lt=before)
    page = list(orders[:40])
    latest = _latest([eco.pk for eco in page])
    created = 0
    for eco in page:
        if any(_eligible(latest.get((eco.pk, source_sha256(text))), now) for text in _sources(eco)):
            created += enqueue(eco.pk, reason='daily_catch_up', limit=room - created, now=now)
            if created >= room:
                # Revisit the last ECO if only some of its details fit.
                cache.set(CURSOR, eco.pk + 1, timeout=86400)
                return created
    cache.set(CURSOR, page[-1].pk if len(page) == 40 else None, timeout=86400)
    return created


def _display(text, eco_id, latest):
    job = latest.get((eco_id, source_sha256(text)))
    state = {'language': 'ko', 'status': 'pending', 'text': '', 'translated_at': None,
             'model_name': '', 'prompt_version': PROMPT_VERSION}
    if job and _accepted(job):
        state.update(status='translated', text=job.result_payload['translation'],
                     translated_at=job.completed_at.isoformat(), model_name=job.model_name)
    elif len(text) > MAX_SOURCE_LENGTH or (job and job.status not in ACTIVE):
        state['status'] = 'failed'
    return state


def attach_translations(records, *, include_details=False):
    """Decorate serialized responses only. One read for the entire page."""
    # A 100-row list needs no per-part translation history. Bound the read
    # to visible source fingerprints, even if an ECO has hundreds of parts.
    digests = {source_sha256(item[k]) for item in records for k in HEADER_FIELDS
               if needs_translation(item.get(k))}
    if include_details:
        digests.update(source_sha256(row['change_details']) for item in records for row in item.get('details', [])
                       if needs_translation(row.get('change_details')))
    latest = _latest([item['id'] for item in records], digests)
    for item in records:
        item['translations'] = {
            key: _display(item[key], item['id'], latest)
            for key in HEADER_FIELDS if needs_translation(item.get(key))
        }
        if include_details:
            for row in item.get('details', []):
                if needs_translation(row['change_details']):
                    row['translations'] = {'change_details': _display(row['change_details'], item['id'], latest)}


def worker_claim(job):
    # The deployed v3 Chinese → Korean handler calls the source document's
    # positive integer key report_id. Supply this wire alias only on claim.
    # Stored scope and publication always use eco_id, never a QualityReport FK.
    job.scope = {**job.scope, 'report_id': job.scope['eco_id']}
    job.input_payload = {**job.input_payload, 'report_id': job.scope['eco_id']}


def accept(job, candidate, prompt_version):
    scope, payload = job.scope, job.input_payload
    source = payload.get('source_text')
    eco_id = scope.get('eco_id')
    if (job.job_type != AiJob.JOB_TYPE_QUALITY_TRANSLATION or scope.get('trigger') != TRIGGER
            or type(eco_id) is not int or eco_id < 1 or job.created_by_id is not None
            or scope.get('model_id') != MODEL_ID or scope.get('language') != 'ko'
            or prompt_version != PROMPT_VERSION or scope.get('prompt_version') != PROMPT_VERSION
            or any(payload.get(k) != v for k, v in scope.items())
            or payload.get('schema_version') != SCHEMA_VERSION
            or not isinstance(source, str) or not needs_translation(source) or len(source) > MAX_SOURCE_LENGTH
            or scope.get('source_sha256') != source_sha256(source)
            or candidate.get('schema_version') != SCHEMA_VERSION or candidate.get('language') != 'ko'
            or candidate.get('source_sha256') != scope['source_sha256']
            or candidate.get('source') != 'local_qwen38_translation' or candidate.get('llm_fallback') is not False):
        raise ValidationError({'translation': 'Invalid ECO translation contract.'})
    text = validate_candidate(source, candidate.get('translation'))
    # A token multiset alone cannot detect swapped old/new part numbers.
    def identifiers(value):
        return re.findall(r'[A-Za-z0-9]+(?:[._/%:+-][A-Za-z0-9]+)*|[±≤≥<>→←]', value)
    if identifiers(source) != identifiers(text):
        raise ValidationError({'translation': 'ECO identifiers or their order changed.'})
    result = {'schema_version': SCHEMA_VERSION, 'source': 'local_qwen38_translation', 'language': 'ko',
              'eco_id': eco_id, 'source_sha256': scope['source_sha256'],
              'accepted_translation': False, 'llm_fallback': False}
    eco = _orders().select_for_update().filter(pk=eco_id).first()
    if not eco or source not in _sources(eco):
        return {**result, 'reason': 'eco_source_changed_or_deleted'}
    if _jobs().filter(scope__eco_id=eco_id, scope__source_sha256=scope['source_sha256'], pk__gt=job.pk).exists():
        return {**result, 'reason': 'superseded_eco_translation'}
    return {**result, 'accepted_translation': True, 'translation': text}
