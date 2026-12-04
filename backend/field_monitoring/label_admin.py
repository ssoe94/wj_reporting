"""Station configuration revisions and station-bound physical print/read evidence."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from config.authentication import ScopedJWTAuthentication
from .base import FieldAPIView
from .contract import CONTRACT, ContractError, read_device_json
from .device_views import _device_identity, _lock_station
from .label_document import items, keys, require, text, validate
from .label_format import digest, normalize, preview
from .models import FieldLabelConfigRevision, FieldLabelPrintProof, FieldStation
from .permissions import can_view_field_monitoring


class CanEditLabelConfig(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return can_view_field_monitoring(user) and (
            user.is_superuser or user.groups.filter(name='field-label-editors').exists()
        )


class AdminView(FieldAPIView):
    authentication_classes = (ScopedJWTAuthentication,)
    permission_classes = (IsAuthenticated, CanEditLabelConfig)


def latest(station):
    return station.label_revisions.order_by('-version').first()


def approved(station, version=None):
    rows = station.label_revisions.filter(state='approved')
    if version is not None:
        rows = rows.filter(version__lte=version)
    return rows.order_by('-version').first()


def approved_envelope(station):
    row = approved(station)
    if row:
        return {'version': row.version, 'state': row.state, 'document': row.document, 'digest': row.digest}
    return None


def _summary(row, full=False):
    if not row:
        return None
    result = dict(version=row.version, state=row.state, actor=row.actor_name, reason=row.reason,
                  at=row.at, evidence=row.evidence)
    if full:
        result['document'] = row.document
    return result


def _proof_rows(draft):
    if not draft:
        return []
    labels = {digest(label): label for label in draft.document['labels']}
    return [dict(group=labels[p.digest]['group'], parts=labels[p.digest]['parts'],
                 version=draft.version, digest=p.digest, test_print_ref=p.test_print_ref,
                 rescan_ref=p.rescan_ref, at=p.at.isoformat()) for p in draft.proofs.order_by('pk')]


def snapshot(station, user):
    last = latest(station)
    version = last.version if last else 0
    draft = last if last and last.state == 'draft' else None
    history = station.label_revisions.filter(version__lte=version).defer('document').order_by('-version')[:50]
    return dict(station_id=station.station_id, version=version, can_approve=user.is_superuser,
                approved=_summary(approved(station, version), True), draft=_summary(draft, True),
                proofs=_proof_rows(draft),
                required_proofs=[dict(digest=h, group=doc['group'], parts=doc['parts'])
                                 for h, doc in (changed_labels(draft) if draft else {}).items()],
                history=[_summary(r) for r in history])


def proof_context(document, label):
    parts = set(label['parts'])
    settings = document['settings']
    ordered = lambda rows: sorted((r for r in rows if r['part_no'] in parts), key=lambda r: r['part_no'])
    return digest({'parts': ordered(document['parts']), 'reading_rules': ordered(document['reading_rules']),
                   'ports': {k: settings['ports'][k] for k in ('reader', 'scanner_a', 'scanner_b') if k in settings['ports']},
                   'printer': settings['printer']})


def changed_labels(draft):
    prior = approved(draft.station, draft.version)
    current = {digest(label): label for label in draft.document['labels']}
    if not prior:
        return current
    old, new = prior.document, draft.document
    previous = {digest(label) for label in old['labels']}
    return {sig: label for sig, label in current.items()
            if sig not in previous or proof_context(old, label) != proof_context(new, label)}


def _stale(version):
    return Response({'code': 'stale_version', 'version': version}, status=409)


class LabelStationsView(AdminView):
    def get(self, request):
        rows = FieldStation.objects.order_by('station_id').values('station_id', 'display_name')
        return Response({'stations': list(rows), 'can_approve': request.user.is_superuser})


class LabelConfigView(AdminView):
    def get(self, request, station_id):
        return Response(snapshot(get_object_or_404(FieldStation, station_id=station_id), request.user))

    def put(self, request, station_id):
        return _write(request, station_id, approving=False)


class LabelApprovalView(AdminView):
    def post(self, request, station_id):
        if not request.user.is_superuser:
            return Response({'code': 'approval_permission'}, status=403)
        return _write(request, station_id, approving=True)


def _approval(draft, claimed):
    required = changed_labels(draft)
    actual = _proof_rows(draft)
    require(set(required) == {p['digest'] for p in actual}, 'physical_proof_required')
    fields = 'group parts test_print_ref rescan_ref'
    for row in items(claimed, 24):
        keys(row, fields)
    expected = [{k: p[k] for k in fields.split()} for p in actual]
    require(sorted(map(digest, claimed)) == sorted(map(digest, expected)), 'physical_proof_mismatch')
    return actual


def _write(request, station_id, approving):
    body = request.data
    try:
        keys(body, 'expected_version reason ' + ('evidence' if approving else 'document'))
        require(type(body['expected_version']) is int and body['expected_version'] >= 0, 'invalid_version')
        reason = text(body['reason'], 240)
        with transaction.atomic():
            station = get_object_or_404(FieldStation.objects.select_for_update(), station_id=station_id)
            current = latest(station)
            version = current.version if current else 0
            if body['expected_version'] != version:
                return _stale(version)
            if approving:
                require(current and current.state == 'draft', 'draft_required')
                document = current.document
                evidence = _approval(current, body['evidence'])
            else:
                document = validate(body['document'], station.station_id)
                evidence = []
            FieldLabelConfigRevision.objects.create(
                station=station, version=version + 1, state='approved' if approving else 'draft',
                document=document, digest=digest(document), evidence=evidence, actor=request.user,
                actor_name=request.user.get_username(), reason=reason)
            return Response(snapshot(station, request.user))
    except (TypeError, ValueError) as exc:
        return _invalid(exc)


def _invalid(exc):
    # Do not reflect raw JSON or Python exception messages.
    code = str(exc)
    return Response({'code': code if code.isascii() and code.replace('_', '').isalpha() else 'invalid_document'}, status=400)


class LabelPreviewView(AdminView):
    def post(self, request, station_id):
        get_object_or_404(FieldStation, station_id=station_id)
        try:
            keys(request.data, 'label')
            return Response(preview(normalize(request.data['label'])))
        except (TypeError, ValueError) as exc:
            return _invalid(exc)


def _challenge(draft, label_digest):
    key = f'{draft.station_id}:{draft.version}:{label_digest}'
    return salted_hmac('field-label-print-proof-v1', key, algorithm='sha256').hexdigest()[:10].upper()


class LabelProofView(FieldAPIView):
    """Device token on the station's outbound connection; this route cannot approve or issue."""
    authentication_classes = ()
    permission_classes = ()
    parser_classes = ()

    def get(self, request):
        try:
            credential = _device_identity(request)
            if request.query_params:
                raise ContractError('unexpected_query')
            draft = latest(credential.station)
            labels = []
            if draft and draft.state == 'draft':
                for signature, doc in changed_labels(draft).items():
                    labels.append({'digest': signature, 'document': doc, 'context_digest': proof_context(draft.document, doc),
                                   'challenge': _challenge(draft, signature)})
            cfg = draft.document['settings'] if draft and draft.state == 'draft' else {}
            return Response({'contract': CONTRACT, 'station_id': credential.station.station_id, 'printer': cfg.get('printer', ''),
                             'reader': cfg.get('ports', {}).get('reader', ''),
                             'version': draft.version if draft else 0, 'labels': labels})
        except ContractError as exc:
            return self.denied(exc)

    def post(self, request):
        try:
            credential = _device_identity(request)
            if request.query_params:
                raise ContractError('unexpected_query')
            _, body = read_device_json(request)
            keys(body, 'version digest test_print_ref rescan_ref scan')
            require(type(body['version']) is int and isinstance(body['digest'], str), 'invalid_proof')
            with transaction.atomic():
                station = _lock_station(credential)
                draft = latest(station)
                if not draft or draft.state != 'draft' or body['version'] != draft.version:
                    return _stale(draft.version if draft else 0)
                require(body['digest'] in changed_labels(draft), 'unknown_label_digest')
                challenge = _challenge(draft, body['digest'])
                require(constant_time_compare(body['scan'], 'TEST:' + challenge)
                        and body['test_print_ref'] == 'P054-' + challenge
                        and body['rescan_ref'] == 'R054-' + challenge, 'physical_proof_mismatch')
                proof, created = FieldLabelPrintProof.objects.get_or_create(
                    revision=draft, digest=body['digest'], defaults={
                        'credential': credential, 'test_print_ref': body['test_print_ref'], 'rescan_ref': body['rescan_ref']})
                return Response({'contract': CONTRACT, 'station_id': station.station_id, 'version': draft.version,
                                 'digest': proof.digest, 'recorded': True}, status=201 if created else 200)
        except ContractError as exc:
            return self.denied(exc)
        except (TypeError, ValueError) as exc:
            return _invalid(exc)

    @staticmethod
    def denied(exc):
        return Response({'code': exc.code}, status=exc.status,
                        headers={'WWW-Authenticate': 'WJField'} if exc.status == 401 else None)
