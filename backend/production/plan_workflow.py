"""Additive local preparation. This module has no credential or MES write access."""
import hashlib
import json
import uuid
from collections import Counter
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from .mes_execution_contract import mes_id
from .plan_workflow_read_context import (PlanWorkflowReadContext, group_execution_records,
                                         order_read_context)
from .models import (ProductionPlan, ProductionExecution, PlanWorkflowLock, PlanWorkIdentity, PlanWorkRevision,
                     PlanMaterialApproval, PlanMaterialDefault, PlanWorkOrder,
                     PlanMesRequest, PlanMesRequestEvent)
from .plan_request_recovery import latest_request, payload_was_attempted

FIELDS = ('plan_date', 'plan_type', 'machine_name', 'part_no', 'lot_no', 'model_name',
          'part_spec', 'product_family_code', 'product_family_name', 'is_finished_product',
          'sequence', 'planned_quantity')
SHANGHAI = ZoneInfo('Asia/Shanghai')


class WorkflowConflict(APIException):
    status_code = 409
    default_detail = '계획이 변경되었습니다. 최신 버전을 확인하세요. / 计划已变更，请确认最新版本。'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':')).encode()).hexdigest()


def decimal_text(value):
    if isinstance(value, (bool, float)) or not isinstance(value, (str, int, Decimal)):
        raise ValidationError('정확한 소수 문자열이 필요합니다. / 请使用精确的数量字符串。')
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValidationError('Invalid quantity.') from None
    if not number.is_finite() or number < 0 or number > Decimal('1000000000000000') or number.as_tuple().exponent < -10:
        raise ValidationError('Quantity out of range/precision.')
    return format(number, 'f')


def text(value, maximum=255):
    if not isinstance(value, str) or not value.strip() or value.strip() == '-' or len(value) > maximum:
        raise ValidationError('유효한 값이 필요합니다. / 请输入有效值。')
    return value.strip()


def optional_text(value):
    # Preserve absent versions/setup identities instead of inventing values.
    if value is None or isinstance(value, str) and not value.strip():
        return ''
    return text(value)


def exact_id(value):
    # API input is text: JavaScript numbers may already have lost precision.
    if not isinstance(value, str):
        raise ValidationError('MES ID must be a decimal string.')
    try:
        return str(mes_id(value))
    except ValueError:
        raise ValidationError('Invalid MES ID.') from None


def lock_type(plan_type):
    # Seeded in the additive migration; all plan writers use this protocol.
    return PlanWorkflowLock.objects.select_for_update().get(plan_type=plan_type)


def snapshot(plan):
    result = {field: getattr(plan, field) for field in FIELDS}
    result['plan_date'] = str(result['plan_date'])
    # Match the migration's lossless representation of the legacy FloatField.
    # Reading/history must not apply the narrower MES write precision contract.
    result['planned_quantity'] = format(Decimal(str(result['planned_quantity'])), 'f')
    return result


def revision_matches_plan(revision, plan):
    """Compare legacy FloatField quantities without rewriting audit fingerprints.

    An upload may record '780' before the ORM reads it back as '780.0'. Only
    quantity formatting is equivalent; every other field and stored hash must
    still match, including identity/sequence and the revision's own integrity.
    """
    if revision is None or not isinstance(revision.snapshot, dict):
        return False
    stored = revision.snapshot
    if revision.fingerprint != digest(stored):
        return False
    current = snapshot(plan)
    normalized = []
    for value in (stored, current):
        quantity = value.get('planned_quantity')
        if type(quantity) is not str:
            return False
        try:
            number = Decimal(quantity)
        except InvalidOperation:
            return False
        if not number.is_finite():
            return False
        text_quantity = format(number, 'f')
        if '.' in text_quantity:
            text_quantity = text_quantity.rstrip('0').rstrip('.')
        normalized.append({**value, 'planned_quantity': text_quantity if number else '0'})
    return digest(normalized[0]) == digest(normalized[1])


def valid_plan_quantity(value):
    try:
        decimal_text(value)
    except ValidationError:
        return False
    return True


def _record(plan, actor, change, *, resolution='identified', candidates=None, reason=''):
    previous = None
    if plan.work_uid:
        work = PlanWorkIdentity.objects.get(uid=plan.work_uid)
        previous = work.revisions.get(version=work.current_version)
        if revision_matches_plan(previous, plan) and work.active:
            plan.work_version = work.current_version
            return previous
        work.current_version += 1
        work.active = True
    else:
        work = PlanWorkIdentity.objects.create(plan_type=plan.plan_type, resolution=resolution,
                                             candidates=candidates or [])
        plan.work_uid = work.uid
    work.save()
    plan.work_version = work.current_version
    revision = PlanWorkRevision.objects.create(work=work, version=work.current_version,
        snapshot=snapshot(plan), fingerprint=digest(snapshot(plan)), change=change, actor=actor, reason=reason)
    if previous and previous.snapshot.get('planned_quantity') != revision.snapshot.get('planned_quantity') \
            and all(previous.snapshot.get(key) == revision.snapshot.get(key)
                    for key in FIELDS if key != 'planned_quantity'):
        approved = previous.approvals.order_by('-id').first()
        if approved and valid_plan_quantity(revision.snapshot['planned_quantity']):
            from copy import deepcopy
            carried = deepcopy(approved.snapshot)
            carried.update(quantity=revision.snapshot['planned_quantity'], version=revision.version)
            carried['confirmation_origin'] = carried.get('confirmation_origin') or {
                'approval_id': approved.pk, 'approved_at': approved.created_at.isoformat()}
            for item in carried['inputs']:
                with localcontext() as numeric_context:
                    numeric_context.prec = 100
                    required = Decimal(carried['quantity']) * Decimal(item['numerator']) / Decimal(item['denominator'])
                    item['required_quantity'] = format(required.normalize(), 'f')
            PlanMaterialApproval.objects.create(revision=revision, snapshot=carried,
                fingerprint=digest(carried), actor=approved.actor,
                reason='수량 변경: 이전 원료 확인 유지 / 数量变更：沿用原料确认')
    ProductionPlan.objects.filter(pk=plan.pk).update(work_uid=plan.work_uid, work_version=plan.work_version)
    # Unsent older requests cannot become executable. Sent/uncertain requests remain fenced.
    for order in PlanWorkOrder.objects.filter(plan_type=plan.plan_type):
        if str(work.uid) in order.members:
            for request in order.requests.filter(state__in=['disabled', 'prepared']):
                request.state = 'superseded'
                request.save(update_fields=['state', 'updated_at'])
                PlanMesRequestEvent.objects.create(request=request, state='superseded')
    return revision


def retire(plan, actor):
    if not plan.work_uid:
        _record(plan, actor, 'baseline')
    work = PlanWorkIdentity.objects.get(uid=plan.work_uid)
    work.active = False
    work.current_version += 1
    work.save()
    PlanWorkRevision.objects.create(work=work, version=work.current_version, snapshot=snapshot(plan),
                                   fingerprint=digest(snapshot(plan)), change='removed', actor=actor)
    for order in PlanWorkOrder.objects.filter(plan_type=plan.plan_type):
        if str(work.uid) in order.members:
            for request in order.requests.filter(state__in=['disabled', 'prepared']):
                request.state = 'superseded'
                request.save(update_fields=['state', 'updated_at'])
                PlanMesRequestEvent.objects.create(request=request, state='superseded')


def identity_key(plan):
    return (str(plan.plan_date), plan.machine_name, plan.part_no, plan.lot_no or '',
            plan.model_name or '', plan.part_spec or '')


def replace_uploaded_plans(plans, available_days, plan_type, actor):
    """Keep legacy delete/recreate behavior; only unambiguous unmoved rows reuse UID."""
    lock_type(plan_type)
    old = list(ProductionPlan.objects.filter(plan_date__in=available_days, plan_type=plan_type))
    for row in old:
        if not row.work_uid:
            _record(row, actor, 'baseline', resolution='identified' if row.part_no else 'confirmation')
    old_counts, new_counts = Counter(map(identity_key, old)), Counter(map(identity_key, plans))
    reusable = {identity_key(row): row for row in old if old_counts[identity_key(row)] == 1}
    prior_candidates = []
    for work in PlanWorkIdentity.objects.filter(plan_type=plan_type).prefetch_related('revisions'):
        previous = next((r for r in work.revisions.all() if r.version == work.current_version), None)
        if previous: prior_candidates.append((str(work.uid), previous.snapshot['part_no']))
    used = set()
    for row in plans:
        key = identity_key(row)
        candidate = reusable.get(key)
        if (candidate and new_counts[key] == 1 and row.part_no and row.sequence == candidate.sequence):
            row.work_uid, row.work_version = candidate.work_uid, candidate.work_version
            used.add(candidate.work_uid)
    for row in old:
        if row.work_uid not in used:
            retire(row, actor)
    deleted_count, _ = ProductionPlan.objects.filter(plan_date__in=available_days, plan_type=plan_type).delete()
    ProductionPlan.objects.bulk_create(plans)
    for row in plans:
        if row.work_uid:
            _record(row, actor, 'changed')
        else:
            candidates = [uid for uid, part in prior_candidates if row.part_no and part == row.part_no]
            ambiguous = bool(candidates) or new_counts[identity_key(row)] > 1 or not row.part_no
            _record(row, actor, 'added', resolution='confirmation' if ambiguous else 'identified',
                    candidates=candidates[:100])
    return deleted_count


def resolve_identity(plan, data, actor):
    if type(data.get('version')) is not int or data.get('version') != plan.work_version:
        raise WorkflowConflict()
    reason = text(data.get('reason'), 500)
    current = PlanWorkIdentity.objects.get(uid=plan.work_uid)
    if current.resolution != 'confirmation':
        raise WorkflowConflict('Identity is already resolved.')
    target = data.get('previous_uid')
    if target:
        if target not in current.candidates:
            raise ValidationError('Choose a recorded candidate.')
        work = PlanWorkIdentity.objects.get(uid=target, plan_type=plan.plan_type)
        if work.active or ProductionPlan.objects.filter(work_uid=work.uid).exists():
            raise WorkflowConflict('Previous identity is still active; cannot merge rows.')
        retire(plan, actor)
        plan.work_uid = work.uid
        _record(plan, actor, 'identity_confirmed', reason=reason)
    else:
        current.resolution = 'identified'
        current.save(update_fields=['resolution'])
        # Identity decision is a new immutable version and invalidates old approvals.
        current.current_version += 1
        current.save(update_fields=['current_version'])
        plan.work_version = current.current_version
        ProductionPlan.objects.filter(pk=plan.pk).update(work_version=plan.work_version)
        PlanWorkRevision.objects.create(work=current, version=current.current_version,
            snapshot=snapshot(plan), fingerprint=digest(snapshot(plan)), change='identity_confirmed', actor=actor, reason=reason)
    return {'uid': str(plan.work_uid), 'version': plan.work_version, 'reason': reason}


def material_catalog():
    """One stored original dataset, no live call, ID/code or unit fallback."""
    from inventory.models import RawMaterialMESDataset
    meta = RawMaterialMESDataset.objects.filter(kind='inventory').only('id', 'refreshed_at').first()
    if not meta:
        return {'source': 'stored_mes_inventory', 'dataset_id': None, 'refreshed_at': None, 'materials': []}
    dataset = RawMaterialMESDataset.objects.get(pk=meta.pk)
    options = {}
    for row in dataset.payload:
        if not isinstance(row, dict) or row.get('syntheticZero'):
            continue
        material, amount = row.get('material'), row.get('amount')
        if not isinstance(material, dict) or not isinstance(amount, dict):
            continue
        unit = amount.get('unit')
        if not isinstance(unit, dict):
            continue
        try:
            item = {'material_id': str(mes_id(material.get('id'))), 'material_code': text(material.get('code')),
                    'material_name': text(material.get('name')), 'unit_id': str(mes_id(unit.get('id'))),
                    'unit_name': text(unit.get('name')), 'material_version': material.get('version') or ''}
            key = digest(item)
            options[key] = {**item, 'key': key, 'dataset_id': dataset.pk}
        except (ValueError, APIException):
            continue
    # A code with different MES IDs is shown but cannot be approved automatically.
    codes = {}
    for item in options.values():
        codes.setdefault(item['material_code'], set()).add(item['material_id'])
    for item in options.values():
        item['selectable'] = len(codes[item['material_code']]) == 1
    return {'source': 'stored_mes_inventory', 'dataset_id': dataset.pk,
            'refreshed_at': dataset.refreshed_at.isoformat(), 'materials': list(options.values())[:1000]}


def approve_materials(plan, data, actor):
    if type(data.get('version')) is not int or data.get('version') != plan.work_version or str(plan.work_uid) != data.get('uid'):
        raise WorkflowConflict()
    work = PlanWorkIdentity.objects.get(uid=plan.work_uid)
    if not work.active or not plan.part_no:
        raise WorkflowConflict('Part가 있는 현재 계획이 필요합니다. / 需要有品号的当前计划。')
    # Displaying a legacy value is not authorization to round or send it.
    decimal_text(snapshot(plan)['planned_quantity'])
    catalog = material_catalog()
    choices = {row['key']: row for row in catalog['materials'] if row['selectable']}
    rows = data.get('inputs')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
        raise ValidationError('Select 1–20 materials.')
    inputs = []
    for row in rows:
        if not isinstance(row, dict) or row.get('key') not in choices:
            raise ValidationError('Material source changed or invalid ID/unit.')
        item = choices[row['key']]
        if data.get('dataset_id') != catalog['dataset_id']:
            raise WorkflowConflict('MES material dataset changed; review the selection.')
        numerator = decimal_text(row.get('numerator'))
        denominator = decimal_text(row.get('denominator'))
        if Decimal(numerator) <= 0 or Decimal(denominator) <= 0:
            raise ValidationError('A positive reviewed BOM ratio is required.')
        with localcontext() as context:
            context.prec = 100
            required = Decimal(str(plan.planned_quantity)) * Decimal(numerator) / Decimal(denominator)
        inputs.append({**item, 'material_version': optional_text(row.get('material_version'))
                       or optional_text(item['material_version']),
                       'numerator': numerator, 'denominator': denominator,
                       'required_quantity': decimal_text(format(required, 'f'))})
    if len({row['material_id'] for row in inputs}) != len(inputs):
        raise ValidationError('Duplicate material.')
    setup = {key: text(data.get(key)) for key in ('bom_version', 'resource_code',
              'process_code', 'process_num', 'route_code', 'output_unit_name')}
    setup['output_version'] = optional_text(data.get('output_version'))
    setup['mold_code'] = optional_text(data.get('mold_code'))
    setup['output_unit_id'] = exact_id(data.get('output_unit_id'))
    setup['inputs'] = sorted(inputs, key=lambda row: row['material_id'])
    setup['source_refreshed_at'] = catalog['refreshed_at']
    return save_material_approval(plan, setup, actor, data.get('reason'))


def save_material_approval(plan, setup, actor, reason):
    """Persist an already validated complete input snapshot using the existing audit."""
    work = PlanWorkIdentity.objects.get(uid=plan.work_uid)
    setup['quantity'] = decimal_text(str(plan.planned_quantity))
    setup['uid'], setup['version'] = str(plan.work_uid), plan.work_version
    revision = work.revisions.get(version=plan.work_version)
    reason = text(reason, 500)
    previous = revision.approvals.order_by('-id').first()
    if (previous and previous.fingerprint == digest(setup)
            and previous.actor_id == actor.pk and previous.reason == reason):
        return previous
    for order in PlanWorkOrder.objects.filter(plan_type=plan.plan_type):
        if str(plan.work_uid) in order.members:
            for request in order.requests.filter(state__in=['disabled', 'prepared']):
                request.state = 'superseded'
                request.save(update_fields=['state', 'updated_at'])
                PlanMesRequestEvent.objects.create(request=request, state='superseded')
    return PlanMaterialApproval.objects.create(revision=revision, snapshot=setup,
        fingerprint=digest(setup), reason=reason, actor=actor)


def setup_snapshot(approval):
    result = {key: value for key, value in approval.snapshot.items() if key not in ('uid', 'version', 'quantity', 'source_refreshed_at', 'confirmation_origin')}
    result['inputs'] = [{key: value for key, value in row.items()
                        if key not in ('key', 'dataset_id', 'selectable', 'required_quantity')}
                       for row in result['inputs']]
    return result


def serialize_row(plan, context=None):
    if context is None:
        context = PlanWorkflowReadContext(plan.plan_date, plan.plan_date, plan.plan_type)
    context.load_display()
    work = context.works.get(plan.work_uid)
    candidate_uids = {str(uuid.UUID(uid)) for uid in work.candidates} if work else set()
    approval = context.approval(plan)
    row_snapshot = snapshot(plan)
    previous_approval = None
    if work and not approval:
        previous_approval = next((item for item in context.approvals_by_work[work.uid]
                                  if item.revision.version < plan.work_version), None)
        if previous_approval and any(previous_approval.revision.snapshot[key] != row_snapshot[key] for key in ('part_no', 'machine_name')):
            previous_approval = None
    defaults = context.defaults[plan.part_no]
    default = next((item for item in defaults if item.effective_from <= plan.plan_date), None)
    latest_default = max(defaults, key=lambda item: item.version, default=None)
    return {'id': plan.pk, 'uid': str(plan.work_uid) if plan.work_uid else None, 'version': plan.work_version,
        **row_snapshot, 'quantity_valid': valid_plan_quantity(row_snapshot['planned_quantity']),
        'material_proposal': context.proposal(plan),
        'identity_state': work.resolution if work else 'confirmation',
        'candidates': work.candidates if work else [],
        'candidate_details': [item for uid, item in context.candidate_details.items()
                              if uid in candidate_uids] if work else [],
        'approval': {'id': approval.pk, 'snapshot': approval.snapshot, 'actor_id': approval.actor_id,
                     'actor_name': (approval.actor.first_name or approval.actor.username) if approval.actor else '',
                     'approved_at': (approval.snapshot.get('confirmation_origin') or {}).get(
                         'approved_at', approval.created_at.isoformat())} if approval else None,
        'previous_approval': {'snapshot': previous_approval.snapshot} if previous_approval else None,
        'default_version': latest_default.version if latest_default else 0,
        'recommendation': {'version': default.version, 'snapshot': default.snapshot} if default else None}


def execution_records(plan):
    # A direct edit can change sequence while retaining its explicit UID. Check
    # historical composite keys conservatively; never assign these as MES totals.
    return group_execution_records([[plan]], snapshot)[0].items()


def preview(start, end, plan_type, context=None):
    """One selected plan row is one 08:00–08:00 work order; GET only reads DB."""
    from .plan_daily_orders import daily_code
    context = context or PlanWorkflowReadContext(start, end, plan_type)
    groups = []
    for plan in context.plans:
        approval = context.approval(plan)
        row_snapshot = snapshot(plan)
        setup = setup_snapshot(approval) if approval else None
        blockers = ['plan_scope_truncated'] if context.truncated else []
        if not valid_plan_quantity(row_snapshot['planned_quantity']):
            blockers.append('plan_quantity_review')
        if not plan.part_no or not plan.part_no.strip() or plan.part_no.strip() == '-':
            blockers.append('missing_part')
        elif not approval:
            blockers.append('material_confirmation')
        code = daily_code(plan_type, plan.machine_name, plan.plan_date, plan.sequence)
        if code is None:
            blockers.append('daily_order_identity_invalid')
        uid = str(plan.work_uid) if plan.work_uid else None
        groups.append({'plan_type': plan_type, 'machine_name': plan.machine_name,
            'part_no': plan.part_no, 'lot_no': plan.lot_no or '', 'sequence': plan.sequence,
            'daily_order': True, 'daily_code': code,
            'first_date': str(plan.plan_date), 'last_date': str(plan.plan_date),
            'members': [uid], 'quantity': row_snapshot['planned_quantity'],
            'setup': setup, 'setup_fingerprint': digest(setup) if setup else '',
            'blockers': blockers, 'approval_ids': [approval.pk] if approval else [],
            'versions': {uid: plan.work_version}, '_plans': [plan]})
    executions = group_execution_records([group.pop('_plans') for group in groups], snapshot)
    slot_counts = Counter(group['daily_code'] for group in groups)
    by_member, unresolved, pending_disabled = order_read_context(plan_type) if groups else ({}, set(), {})
    by_code = {order.code: order for orders in by_member.values() for order in orders}
    results = []
    for group, execution in zip(groups, executions):
        if slot_counts[group['daily_code']] > 1:
            group['blockers'].append('daily_order_duplicate_slot')
        # Validate each daily row independently; historical orders stay intact.
        if not valid_plan_quantity(group['quantity']) and 'plan_quantity_review' not in group['blockers']:
            group['blockers'].append('plan_quantity_review')
        group['planned_start'] = datetime.combine(date.fromisoformat(group['first_date']), time(8), SHANGHAI).isoformat()
        group['planned_end'] = datetime.combine(date.fromisoformat(group['last_date']) + timedelta(days=1), time(8), SHANGHAI).isoformat()
        overlaps = list({order.uid: order for uid in group['members']
                         for order in by_member.get(uid, ())}.values())
        # Daily replacements keep every old order and receive a new readable
        # generation code. Only the newest same-target generation is reusable.
        if overlaps and all(order.approved_snapshot.get('daily_order') for order in overlaps):
            newest = max(overlaps, key=lambda order: (order.created_at, str(order.uid)))
            same_target = all(group.get(key) == newest.approved_snapshot.get(key)
                              for key in ('part_no', 'machine_name', 'lot_no', 'planned_start', 'sequence'))
            overlaps = [newest] if same_target else []
        group['operation'] = 'create'
        group['work_order_code'] = None
        group['mes_id'] = None
        group['reported_quantity'], group['inbound_quantity'] = None, None
        slot_order = by_code.get(group['daily_code'])
        if slot_order and slot_order not in overlaps:
            prefix = group['daily_code'] + '-R'
            generations = [order for code, order in by_code.items()
                           if code == group['daily_code'] or code.startswith(prefix)]
            if any(order.uid in unresolved or order.dispatch_state in ('checking', 'sending', 'uncertain')
                   for order in generations):
                group['blockers'].append('readback_required')
            else:
                for generation in range(2, 1000):
                    candidate = f'{prefix}{generation}'
                    if candidate not in by_code:
                        group['daily_code'] = candidate
                        break
                else:
                    group['blockers'].append('daily_order_code_conflict')
        if overlaps:
            if any(not order.approved_snapshot.get('daily_order') for order in overlaps):
                group['blockers'].append('legacy_order_read_only')
            if len(overlaps) != 1 or not set(overlaps[0].members).issubset(set(group['members'])):
                group['blockers'].append('campaign_members_changed')
            else:
                order = overlaps[0]
                group['work_order_code'] = order.code
                group['mes_id'] = str(order.mes_id) if order.mes_id else None
                group['order_version'] = order.version
                group['operation'] = 'update' if order.mes_id else 'prepare'
                group['reported_quantity'] = str(order.reported_quantity) if order.observed_at else None
                group['inbound_quantity'] = str(order.inbound_quantity) if order.observed_at else None
                if any(group[key] != order.approved_snapshot[key] for key in ('part_no', 'machine_name', 'lot_no')):
                    group['blockers'].append('work_target_changed_review')
                if group['setup_fingerprint'] != order.setup_fingerprint:
                    group['blockers'].append('setup_changed_new_work_review')
                if group['planned_start'] != order.approved_snapshot['planned_start']:
                    group['blockers'].append('planned_start_changed')
                if order.mes_id and not order.observation_complete:
                    group['blockers'].append('mes_observation_incomplete')
                if ('plan_quantity_review' not in group['blockers']
                        and Decimal(group['quantity']) < max(order.reported_quantity, order.inbound_quantity)):
                    group['blockers'].append('below_produced_or_inbound')
                if order.uid in unresolved:
                    group['blockers'].append('readback_required')
                if ('plan_quantity_review' not in group['blockers']
                        and digest(order.approved_snapshot) == digest(_intent(group))):
                    group['operation'] = 'unchanged'
                    if not order.mes_id:
                        from .plan_workflow_contract import build_contract
                        contract, blockers = build_contract(order, _intent(group))
                        pending = pending_disabled.get(order.uid)
                        if pending and (digest(pending.contract) != digest(contract) or pending.blockers != blockers):
                            group['operation'] = 'prepare'
                pending = pending_disabled.get(order.uid)
                if pending and pending.state == 'rejected' and not order.mes_id:
                    from .plan_workflow_contract import build_contract
                    contract, _ = build_contract(order, _intent(group))
                    if payload_was_attempted(order, contract):
                        group['blockers'].append('same_payload_already_attempted')
        if ('plan_quantity_review' not in group['blockers']
                and Decimal(group['quantity']) < sum(execution.values(), Decimal('0'))):
            group['blockers'].append('below_existing_execution_review')
        group['key'] = digest(_intent(group))
        results.append(group)
    return results


def _intent(group):
    return {key: group[key] for key in ('plan_type', 'machine_name', 'part_no', 'lot_no', 'members',
            'versions', 'approval_ids', 'quantity', 'setup', 'setup_fingerprint', 'planned_start', 'planned_end',
        'daily_order', 'sequence')}


@transaction.atomic
def prepare(start, end, plan_type, keys, actor, *, contract_builder=None):
    lock_type(plan_type)
    groups = {group['key']: group for group in preview(start, end, plan_type)}
    if (not isinstance(keys, list) or not 1 <= len(keys) <= 50
            or any(not isinstance(key, str) or len(key) != 64 for key in keys)
            or len(set(keys)) != len(keys)):
        raise ValidationError('Select 1–50 distinct previews.')
    if any(key not in groups for key in keys): raise WorkflowConflict()
    results = []
    for key in keys:
        group = groups[key]
        # Each item is independent: blocked items do not discard prepared items.
        if group['blockers']:
            results.append({'key': key, 'state': 'blocked', 'blockers': group['blockers']})
            continue
        if group['operation'] == 'unchanged':
            results.append({'key': key, 'state': 'unchanged', 'work_order_code': group['work_order_code']})
            continue
        intent = _intent(group)
        if group['operation'] == 'update':
            # C applies the fresh-verified quantity update without replacing the
            # last verified MES intent before the provider confirms it.
            results.append({'key': key, 'state': 'blocked', 'blockers': ['daily_change_action_required'],
                            'work_order_code': group['work_order_code']})
            continue
        if group['work_order_code']:
            order = PlanWorkOrder.objects.get(code=group['work_order_code'])
        else:
            order_uid = uuid.uuid4()
            if PlanWorkOrder.objects.filter(code=group['daily_code']).exists():
                results.append({'key': key, 'state': 'blocked', 'blockers': ['daily_order_code_conflict']})
                continue
            order = PlanWorkOrder.objects.create(uid=order_uid, code=group['daily_code'],
                plan_type=plan_type, members=group['members'], setup_fingerprint=group['setup_fingerprint'],
                approved_snapshot=intent)
        from .plan_workflow_contract import build_contract
        contract, blockers = (contract_builder or build_contract)(order, intent)
        if not order.mes_id and payload_was_attempted(order, contract):
            results.append({'key': key, 'state': 'blocked', 'blockers': ['same_payload_already_attempted']})
            continue
        request_key = digest({'code': order.code, 'intent': intent, 'contract': contract, 'blockers': blockers})
        previous = order.requests.filter(dedupe_key=request_key).first()
        if previous and latest_request(order).pk != previous.pk:
            results.append({'key': key, 'state': 'blocked', 'blockers': ['superseded_request_requires_new_contract']})
            continue
        if group['work_order_code']:
            order.version += 1
            order.members, order.approved_snapshot = group['members'], intent
            order.save(update_fields=['version', 'members', 'approved_snapshot'])
        request, created = PlanMesRequest.objects.get_or_create(dedupe_key=request_key,
            defaults={'work_order': order, 'operation': 'update' if order.mes_id else 'create', 'intent': intent,
                      'contract': contract, 'blockers': blockers, 'actor': actor, 'state': 'disabled'})
        if created:
            for old in order.requests.filter(state='disabled').exclude(pk=request.pk):
                old.state = 'superseded'
                old.save(update_fields=['state', 'updated_at'])
                PlanMesRequestEvent.objects.create(request=old, state='superseded')
            PlanMesRequestEvent.objects.create(request=request, state='disabled', evidence={'write_enabled': False})
        results.append({'key': key, 'uid': str(request.uid), 'state': request.state, 'blockers': request.blockers,
                        'work_order_code': order.code})
    return results


def claim_for_isolated_adapter(request_uid, *, fixture=False):
    """Production transport stays disabled even if an unrelated flag is enabled."""
    if not fixture: raise WorkflowConflict('MES plan writer is disabled.')
    with transaction.atomic():
        plan_type = PlanMesRequest.objects.get(uid=request_uid).work_order.plan_type
        lock_type(plan_type)
        req = PlanMesRequest.objects.select_for_update().get(uid=request_uid)
        if req.state != 'disabled' or req.blockers: raise WorkflowConflict('Request cannot be sent.')
        for uid, version in req.intent['versions'].items():
            if not ProductionPlan.objects.filter(work_uid=uid, work_version=version).exists():
                raise WorkflowConflict('Stale plan version.')
        for approval_id in req.intent['approval_ids']:
            approval = PlanMaterialApproval.objects.get(pk=approval_id)
            if approval.revision.approvals.order_by('-id').first().pk != approval_id:
                raise WorkflowConflict('Material approval changed.')
        req.state, req.attempt = 'sending', req.attempt + 1
        req.save(update_fields=['state', 'attempt', 'updated_at'])
        PlanMesRequestEvent.objects.create(request=req, state='sending')
        return req


@transaction.atomic
def record_adapter_result(request_uid, outcome, *, work_order_id=''):
    req = PlanMesRequest.objects.select_for_update().get(uid=request_uid)
    if req.state != 'sending': raise WorkflowConflict()
    # Even a provider success awaits exact readback; timeout is never retried.
    req.state = 'readback_pending' if outcome == 'acknowledged' else 'uncertain'
    req.save(update_fields=['state', 'updated_at'])
    PlanMesRequestEvent.objects.create(request=req, state=req.state,
        evidence={'work_order_id': exact_id(work_order_id)} if work_order_id else {})


@transaction.atomic
def reconcile_readback(request_uid, evidence):
    """Internal trusted adapter only; no client-supplied completion API."""
    req = PlanMesRequest.objects.select_for_update().select_related('work_order').get(uid=request_uid)
    if req.state not in ('sending', 'uncertain', 'readback_pending', 'review'): raise WorkflowConflict()
    order, intent = req.work_order, req.intent
    expected = {key: intent[key] for key in ('quantity', 'planned_start', 'planned_end', 'setup_fingerprint')}
    expected['work_order_code'] = order.code
    good = (not order.mes_id or evidence.get('work_order_id') == order.mes_id) and evidence.get('complete') is True and all(evidence.get(k) == v for k, v in expected.items())
    if good:
        order.mes_id = exact_id(evidence.get('work_order_id'))
        if evidence.get('scope') != 'creation_snapshot':
            order.reported_quantity = Decimal(decimal_text(evidence.get('reported_quantity')))
            order.inbound_quantity = Decimal(decimal_text(evidence.get('inbound_quantity')))
            order.observed_at, order.observation_complete = timezone.now(), True
        if evidence.get('actual_started_at') and order.actual_started_at is None:
            from django.utils.dateparse import parse_datetime
            started = parse_datetime(evidence['actual_started_at'])
            if not started or timezone.is_naive(started): raise ValidationError('Exact actual start required.')
            order.actual_started_at = started
        order.save()
        req.state = 'confirmed'
    else:
        req.state = 'review'
    req.save(update_fields=['state', 'updated_at'])
    PlanMesRequestEvent.objects.create(request=req, state=req.state, evidence={
        'complete': good, 'scope': evidence.get('scope', 'production_totals'),
        'work_order_id': order.mes_id if good else '', 'checked_at': timezone.now().isoformat()})
    return req.state
