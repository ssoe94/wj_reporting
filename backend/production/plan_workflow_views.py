from datetime import date, timedelta
from uuid import UUID
from collections.abc import Mapping
from django.db import transaction
from django.db.models import Min, Prefetch
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ProductionPlan, PlanMesRequest, PlanMesRequestEvent, PlanMaterialDefault, PlanWorkIdentity, PlanMaterialSourceSnapshot
from .permissions import user_can_edit_plan, user_can_view_plan
from .plan_workflow import (lock_type, serialize_row,
                            resolve_identity, preview, prepare, text, WorkflowConflict)
from .plan_workflow import digest
from .plan_workflow import (save_material_approval, optional_text)
from .plan_bom import read_bom, resolve_inputs
from .plan_workflow_transport import PlanTransportError
from .plan_workflow_read_context import PlanWorkflowReadContext
from .plan_daily_orders import pilot_machines, machine_allowed
from .plan_material_batch import approve_batch, approved_setup
from .plan_service_transport import (writes_enabled, PlanMesServiceTransport, dispatch_service_batch,
                                    recheck_service_creation, READBACK_STATES)


def request_summary(row, current_keys, *, is_current, context=None):
    event = row.audit_events[0] if getattr(row, 'audit_events', []) else None
    evidence = event.evidence if event else {}
    latest = {key: evidence[key] for key in ('outcome', 'mes_id', 'blockers', 'verified_scope') if key in evidence}
    from .plan_daily_dispatch import can_dispatch, DISPATCH_READBACK_STATES
    pilot = row.intent.get('daily_order') is True and machine_allowed(row.intent.get('machine_name'))
    return {'uid': str(row.uid), 'work_order_code': row.work_order.code,
        'operation': row.operation, 'state': row.state, 'blockers': row.blockers,
        'intent': row.intent, 'contract': row.contract, 'attempt': row.attempt,
        'mes_id': row.work_order.mes_id or evidence.get('mes_id', ''), 'last_result': latest,
        'dispatch_state': row.work_order.dispatch_state, 'dispatch_attempt': row.work_order.dispatch_attempt,
        'dispatch_blockers': row.work_order.dispatch_evidence.get('blockers', []),
        'can_send': (is_current and pilot and writes_enabled() and (can_dispatch(row, context) or (
            row.operation == 'create' and row.state in ('disabled', 'prepared', 'failed')
            and row.attempt == 0 and not row.blockers and not row.work_order.mes_id
            and row.contract.get('authentication') == 'service_app'
            and current_keys.get(row.work_order.code) == digest(row.intent)))),
        'can_recheck': is_current and row.operation == 'create' and (row.state in READBACK_STATES
            or row.work_order.dispatch_state in DISPATCH_READBACK_STATES)}


def selected_request(uid, start, end, plan_type):
    try:
        if type(uid) is not str:
            raise ValueError()
        uid = str(UUID(uid))
        req = PlanMesRequest.objects.select_related('work_order').get(uid=uid, work_order__plan_type=plan_type)
        first = date.fromisoformat(req.intent['planned_start'][:10])
        last = date.fromisoformat(req.intent['planned_end'][:10]) - timedelta(days=1)
        if first > end or last < start:
            raise ValueError()
        return req
    except (ValueError, TypeError, KeyError, PlanMesRequest.DoesNotExist):
        raise WorkflowConflict('Request is outside the selected plan scope.') from None


def scope(data):
    if not isinstance(data, Mapping): raise ValidationError('Expected an object.')
    plan_type = data.get('plan_type')
    try:
        start = date.fromisoformat(data.get('start', ''))
        end = date.fromisoformat(data.get('end', ''))
        if not 2000 <= start.year <= end.year <= 2100 or not 0 <= (end - start).days <= 31:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValidationError('Select a date range of at most 32 days.') from None
    if plan_type not in ('injection', 'machining'): raise ValidationError('Invalid plan type.')
    return start, end, plan_type


def selected_plan(plan_id, start, end, plan_type):
    try:
        if isinstance(plan_id, bool): raise ValueError()
        plan = ProductionPlan.objects.get(pk=int(plan_id), plan_type=plan_type,
                                          plan_date__range=(start, end))
        if str(plan.pk) != str(plan_id): raise ValueError()
        return plan
    except (ValueError, TypeError, ProductionPlan.DoesNotExist):
        raise ValidationError('Invalid plan.') from None


def plan_version_matches(plan, data):
    if (type(data.get('version')) is not int or data['version'] != plan.work_version
            or data.get('uid') != str(plan.work_uid)):
        raise WorkflowConflict()


def bom_for_plan(plan, actor_id):
    source = read_bom(plan.part_no, actor_id)
    if source['setup']['process_code'] != {'injection': 'ZS', 'machining': 'JG'}[plan.plan_type]:
        raise ValidationError('mes_bom_process_mismatch')
    return source


def flow_header_context(start, end, plan_type):
    """Stored plan/upload/dispatch evidence only; no MES call or write."""
    from .models import ProductionPlanChangeLog, PlanWorkOrder
    from .plan_lifecycle import business_date
    current = business_date()
    tomorrow = current + timedelta(days=1)
    dispatched = set()
    for order in PlanWorkOrder.objects.filter(plan_type=plan_type, dispatch_state='confirmed',
            approved_snapshot__planned_start__startswith=tomorrow.isoformat()).only('members'):
        dispatched.update(order.members)
    pending = any(str(uid) not in dispatched for uid in ProductionPlan.objects.filter(
        plan_type=plan_type, plan_date=tomorrow).values_list('work_uid', flat=True))
    upload = ProductionPlanChangeLog.objects.filter(plan_type=plan_type, action='upload',
        plan_date__range=(start, end)).order_by('-created_at').values_list('created_at', flat=True).first()
    return {'current_business_date': current.isoformat(), 'tomorrow_pending': pending,
            'latest_upload_at': upload.isoformat() if upload else None}


class PlanWorkflowView(APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ['get', 'post', 'options']

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Cache-Control'] = 'private, no-store'
        return response

    def get(self, request):
        start, end, plan_type = scope(request.query_params)
        if not user_can_view_plan(request.user, plan_type): raise PermissionDenied()
        if request.query_params.get('action') == 'master_gaps':
            return Response({'detail': 'explicit_refresh_required'}, status=405)
        if request.query_params.get('action') == 'bom':
            plan = selected_plan(request.query_params.get('plan_id'), start, end, plan_type)
            cached = PlanMaterialSourceSnapshot.objects.filter(plan_type=plan_type, part_no=plan.part_no).first()
            source = cached.payload.get('bom_source') if cached else None
            return Response(source or {'detail': 'explicit_refresh_required'}, status=200 if source else 409)
        if request.query_params.get('action') == 'material_search':
            if not request.user.is_active or not user_can_edit_plan(request.user, plan_type):
                raise PermissionDenied()
            plan = selected_plan(request.query_params.get('plan_id'), start, end, plan_type)
            cached = PlanMaterialSourceSnapshot.objects.filter(plan_type=plan_type, part_no=plan.part_no).first()
            source = cached.payload.get('bom_source') if cached else None
            if not source:
                raise WorkflowConflict('explicit_refresh_required')
            from .plan_material_selection import search_materials
            try:
                return Response({'material_options': search_materials(plan, source,
                    request.query_params.get('code'), request.user.pk)})
            except PlanTransportError as error:
                return Response({'detail': error.code}, status=502)
        context = PlanWorkflowReadContext(start, end, plan_type)
        groups = preview(start, end, plan_type, context)
        current_keys = {group['work_order_code']: group['key'] for group in groups
            if group['work_order_code'] and not group['blockers']}
        requests, current_requests = [], {}
        for row in PlanMesRequest.objects.filter(work_order__plan_type=plan_type).select_related('work_order')\
                .prefetch_related(Prefetch('events', queryset=PlanMesRequestEvent.objects.order_by('-id'),
                    to_attr='audit_events')).annotate(_first_event=Min('events__id'))\
                .order_by('-created_at', '-_first_event', '-uid')[:100]:
            is_current = current_requests.setdefault(row.work_order_id, row.pk) == row.pk
            requests.append(request_summary(row, current_keys, is_current=is_current, context=context))
        context.load_display()
        return Response({'write_enabled': writes_enabled() and bool(pilot_machines()),
            'daily_order_machines': pilot_machines(), 'rows': [serialize_row(row, context) for row in context.rows],
            **flow_header_context(start, end, plan_type), 'preview': groups,
            'can_edit': request.user.is_active and user_can_edit_plan(request.user, plan_type),
            'can_manage_defaults': request.user.is_active and request.user.is_superuser,
            'requests': requests})

    def post(self, request):
        start, end, plan_type = scope(request.data)
        action = request.data.get('action')
        if action == 'master_gaps':
            if not request.user.is_active or not user_can_view_plan(request.user, plan_type): raise PermissionDenied()
            if plan_type != 'injection': raise ValidationError('mes_master_injection_spec_only')
            from .plan_master_gaps import read_master_gaps
            plans = ProductionPlan.objects.filter(plan_type=plan_type, plan_date__range=(start, end))\
                .order_by('part_no', 'plan_date', 'machine_name', 'id')
            try:
                return Response(read_master_gaps(plans, request.user.pk))
            except PlanTransportError as error:
                return Response({'detail': error.code}, status=502)
        if not request.user.is_active or not user_can_edit_plan(request.user, plan_type): raise PermissionDenied()
        if action in ('prepare', 'send', 'approve_batch') and start != end:
            raise ValidationError('Select one business date.')
        if action == 'refresh_materials':
            from .plan_material_sources import refresh_part_source
            plan = selected_plan(request.data.get('plan_id'), start, end, plan_type)
            plan_version_matches(plan, request.data)
            force = request.data.get('force', False)
            if type(force) is not bool: raise ValidationError('Invalid refresh option.')
            refresh_part_source(plan, request.user.pk, force=force)
            # A plan may change while the explicit bounded provider read runs.
            plan.refresh_from_db()
            plan_version_matches(plan, request.data)
            return Response(PlanWorkflowReadContext(start, end, plan_type).proposal(plan))
        if action == 'approve_batch':
            return Response({'results': approve_batch(start, end, plan_type, request.data.get('rows'),
                request.data.get('reason'), request.user)})
        bom_source = bom_inputs = bom_plan = None
        if action == 'approve':
            if request.data.get('confirmed') is not True:
                raise ValidationError('material_confirmation_required')
            # Provider IO must finish before acquiring the plan mutation lock.
            bom_plan = selected_plan(request.data.get('plan_id'), start, end, plan_type)
            plan_version_matches(bom_plan, request.data)
            if not isinstance(request.data.get('bom_hash'), str):
                raise ValidationError('mes_bom_confirmation_required')
            try:
                bom_source = bom_for_plan(bom_plan, request.user.pk)
                if (request.data['bom_hash'] != bom_source['hash']
                        or request.data.get('bom_version') != bom_source['version']):
                    raise WorkflowConflict('mes_bom_changed')
                bom_plan.refresh_from_db()
                plan_version_matches(bom_plan, request.data)
                from .plan_material_selection import material_options, validate_selection, bind_selection_audit
                approval_context = PlanWorkflowReadContext(start, end, plan_type)
                choices = material_options(bom_plan, bom_source, approval_context)
                selected, selection_reasons, identities = validate_selection(bom_plan, bom_source,
                    request.data.get('inputs'), choices, request.user.pk)
                bom_inputs = bind_selection_audit(resolve_inputs(bom_source, selected, request.user.pk),
                                                  selection_reasons, identities)
            except PlanTransportError as error:
                return Response({'detail': error.code}, status=502)
        if action == 'prepare':
            return Response({'write_enabled': writes_enabled(), 'results': prepare(start, end, plan_type,
                request.data.get('keys'), request.user)})
        if action == 'send':
            if set(request.data) - {'start', 'end', 'plan_type', 'action', 'request_uids'}:
                raise ValidationError('Unexpected send fields.')
            if not writes_enabled() or not pilot_machines():
                return Response({'detail': 'mes_plan_writes_disabled', 'write_enabled': False}, status=409)
            def factory(uid):
                selected_request(uid, start, end, plan_type)
                return PlanMesServiceTransport(actor_id=request.user.pk)
            return Response({'write_enabled': True,
                'results': dispatch_service_batch(request.data.get('request_uids'), factory)})
        if action == 'recheck':
            if set(request.data) - {'start', 'end', 'plan_type', 'action', 'request_uid'}:
                raise ValidationError('Unexpected recheck fields.')
            req = selected_request(request.data.get('request_uid'), start, end, plan_type)
            return Response(recheck_service_creation(req.uid, PlanMesServiceTransport(actor_id=request.user.pk)))
        with transaction.atomic():
            lock_type(plan_type)
            if type(request.data.get('plan_id')) is not int: raise ValidationError('Invalid plan ID.')
            try:
                plan = ProductionPlan.objects.select_for_update().get(pk=request.data.get('plan_id'), plan_type=plan_type)
            except (ValueError, ProductionPlan.DoesNotExist): raise ValidationError('Invalid plan.') from None
            if not start <= plan.plan_date <= end: raise ValidationError('Plan is outside selected dates.')
            if action == 'resolve_identity':
                return Response(resolve_identity(plan, request.data, request.user))
            if action == 'approve':
                plan_version_matches(plan, request.data)
                if (plan.part_no != bom_plan.part_no or not PlanWorkIdentity.objects.filter(
                        uid=plan.work_uid, active=True).exists()):
                    raise WorkflowConflict()
                if request.data.get('resource_code') != plan.machine_name:
                    raise ValidationError('resource_must_match_plan_machine')
                setup = approved_setup(plan, bom_source, bom_inputs,
                    mold_code=optional_text(request.data.get('mold_code')))
                approval = save_material_approval(plan, setup, request.user, request.data.get('reason'))
                return Response({'approval_id': approval.pk, 'snapshot': approval.snapshot}, status=201)
            if action == 'save_default':
                # Separate explicit superuser operation; approval never updates defaults.
                if not request.user.is_superuser: raise PermissionDenied()
                if request.data.get('version') != plan.work_version: raise WorkflowConflict()
                from .models import PlanMaterialApproval
                approval = PlanMaterialApproval.objects.filter(revision__work_id=plan.work_uid,
                    revision__version=plan.work_version).order_by('-id').first()
                if not approval: raise ValidationError('Approve this version first.')
                latest = PlanMaterialDefault.objects.filter(plan_type=plan_type, part_no=plan.part_no).order_by('-version').first()
                expected = latest.version if latest else 0
                if request.data.get('default_version') != expected: raise WorkflowConflict()
                default = PlanMaterialDefault.objects.create(plan_type=plan_type, part_no=plan.part_no,
                    version=expected + 1, effective_from=plan.plan_date, snapshot=approval.snapshot,
                    actor=request.user, reason=text(request.data.get('reason'), 500))
                return Response({'version': default.version}, status=201)
        raise ValidationError('Unknown preparation action.')
