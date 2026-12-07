"""Explicit date-wide confirmation; all provider reads precede the DB lock."""
from copy import deepcopy
from decimal import Decimal, localcontext

from django.db import transaction
from rest_framework.exceptions import ValidationError

from .models import ProductionPlan
from .plan_bom import BomReader, read_bom, resolve_inputs
from .plan_service_transport import PlanMesServiceTransport
from .plan_workflow import (WorkflowConflict, decimal_text, digest, lock_type,
                            save_material_approval, text)
from .plan_workflow_read_context import PlanWorkflowReadContext
from .plan_workflow_transport import PlanTransportError


class BatchBomReader(BomReader):
    """Only request-local memoization; no authority cached across confirmations."""
    def __init__(self, actor_id):
        super().__init__(actor_id)
        self.responses = {}

    def post(self, path, payload):
        key = (path, digest(payload))
        if key not in self.responses:
            self.responses[key] = super().post(path, payload)
        return deepcopy(self.responses[key])


def approved_setup(plan, source, inputs, *, mold_code=''):
    calculated = []
    for item in inputs:
        with localcontext() as context:
            context.prec = 100
            required = Decimal(str(plan.planned_quantity)) * Decimal(item['numerator']) / Decimal(item['denominator'])
            required = decimal_text(format(required.normalize(), 'f'))
        calculated.append({**item, 'required_quantity': required})
    return {**source['setup'], 'inputs': calculated, 'bom_source': source,
            'resource_code': plan.machine_name, 'mold_code': mold_code}


def approve_batch(start, end, plan_type, rows, reason, actor):
    if (start != end or not isinstance(rows, list) or not 1 <= len(rows) <= 50
            or any(not isinstance(row, dict) or type(row.get('plan_id')) is not int
                   or type(row.get('version')) is not int or not isinstance(row.get('uid'), str)
                   or not isinstance(row.get('proposal_hash'), str) for row in rows)
            or len({row['plan_id'] for row in rows}) != len(rows)):
        raise ValidationError('Select 1–50 distinct rows on one business date.')
    reason = text(reason, 500)
    context = PlanWorkflowReadContext(start, end, plan_type)
    plans = {plan.pk: plan for plan in context.rows}
    reader, sources, quality = BatchBomReader(actor.pk), {}, {}
    transport = PlanMesServiceTransport(actor_id=actor.pk)
    outcomes, ready = {}, {}
    for row in rows:
        pk = row['plan_id']
        plan = plans.get(pk)
        if plan is None or (str(plan.work_uid), plan.work_version) != (row['uid'], row['version']):
            outcomes[pk] = {'plan_id': pk, 'state': 'conflict', 'blockers': ['plan_version_changed']}
            continue
        proposal = context.proposal(plan)
        if proposal['proposal_hash'] != row['proposal_hash']:
            outcomes[pk] = {'plan_id': pk, 'state': 'conflict', 'blockers': ['material_proposal_changed']}
            continue
        if not proposal['can_batch_approve']:
            outcomes[pk] = {'plan_id': pk, 'state': 'skipped', 'blockers': proposal['warnings']}
            continue
        try:
            if plan.part_no not in sources:
                sources[plan.part_no] = read_bom(plan.part_no, actor.pk, reader=reader)
            source = sources[plan.part_no]
            if (source['hash'] != proposal['bom_source']['hash']
                    or source['setup']['process_code'] != {'injection': 'ZS', 'machining': 'JG'}[plan_type]):
                raise WorkflowConflict('mes_bom_changed')
            submitted = [{'source_row_id': item['source_row_id'], 'material_code': item['material_code'],
                          **({'numerator': item['numerator']} if item.get('replaceable') else {})}
                         for item in proposal['inputs']]
            from .plan_material_selection import validate_selection, bind_selection_audit
            selected, reasons, identities = validate_selection(plan, source, submitted,
                proposal['material_options'], actor.pk)
            inputs = bind_selection_audit(resolve_inputs(source, selected, actor.pk, reader=reader),
                                          reasons, identities)
            quality_key = digest(inputs)
            if quality_key not in quality:
                transport.verify_input_quality_defaults({'setup': {'inputs': inputs}})
                quality[quality_key] = True
            ready[pk] = approved_setup(plan, source, inputs)
        except WorkflowConflict:
            outcomes[pk] = {'plan_id': pk, 'state': 'conflict', 'blockers': ['mes_bom_changed']}
        except (ValidationError, PlanTransportError):
            outcomes[pk] = {'plan_id': pk, 'state': 'skipped', 'blockers': ['material_source_or_quality_unverified']}
    # Recheck all mutable plan/proposal authority after network IO. No partial
    # approval can be based on a stale UID, recipe, catalog or WJ confirmation.
    with transaction.atomic():
        lock_type(plan_type)
        current = PlanWorkflowReadContext(start, end, plan_type)
        locked = {plan.pk: plan for plan in ProductionPlan.objects.select_for_update().filter(pk__in=ready)}
        for row in rows:
            pk = row['plan_id']
            if pk not in ready:
                continue
            plan = locked.get(pk)
            if (plan is None or (str(plan.work_uid), plan.work_version) != (row['uid'], row['version'])
                    or current.proposal(plan)['proposal_hash'] != row['proposal_hash']):
                outcomes[pk] = {'plan_id': pk, 'state': 'conflict', 'blockers': ['material_proposal_changed']}
                continue
            approval = save_material_approval(plan, ready[pk], actor, reason)
            outcomes[pk] = {'plan_id': pk, 'state': 'approved', 'approval_id': approval.pk, 'blockers': []}
    return [outcomes[row['plan_id']] for row in rows]
