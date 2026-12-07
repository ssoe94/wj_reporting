"""Service APP factory creation; durable per-order fences and exact-code reads.

Only daily-pilot import/dispatch and their explicit readbacks are allowed. There
is no start, amend, report or warehouse writer. BOM contracts verify feeding
controls; creation and dispatch have separate durable outcomes.
"""
import hmac
import uuid
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from .mes_execution_contract import encode_exact_json, parse_json_exact, mes_id
from .models import PlanMesRequest, PlanMesRequestEvent, PlanMaterialApproval, ProductionPlan, PlanWorkRevision
from .plan_workflow import WorkflowConflict, digest, lock_type, revision_matches_plan
from .plan_workflow_contract import CREATE_PATH, build_contract
from .plan_service_contract import approved_quality_states
from .plan_daily_orders import machine_allowed
from .plan_workflow_transport import ORIGINS, ROUTE_BASE, PlanTransportError
from .permissions import user_can_edit_plan
from .plan_request_recovery import (latest_request, payload_was_attempted,
    has_other_unresolved_attempt, observed_identity, known_quality_rejection)

LIST_PATH = '/med/open/v2/work_order/base/_list'
BASE_PATH = '/med/open/v2/work_order/base/_detail'
INPUT_PATH = '/med/open/v2/work_order/input_material/_detail'
MASTER_READ_PATHS = frozenset({
    '/med/open/v2/bom/_list', '/med/open/v2/bom/_detail',
    '/med/open/v2/process_route/_detail', '/material/open/v2/material/_list_by_codes',
    '/med/open/v2/work_order/dispatch_info/_get', '/mfg/open/v2/produce_task/_detail',
})
DISPATCH_PATH = '/med/open/v2/work_order/_dispatch'
CREATE_REQUEST_LIMIT = 3
READBACK_STATES = frozenset({'checking', 'sending', 'uncertain', 'readback_pending', 'review', 'failed'})


def writes_enabled():
    return getattr(settings, 'MES_PLAN_WRITES_ENABLED', False) is True


def _identifier(value):
    try:
        if type(value) not in (int, str):
            raise ValueError()
        return str(mes_id(value))
    except Exception:
        raise PlanTransportError('work_order_id_unverified') from None


@sensitive_variables()
def _body(response, *, exact_code_lookup=False, create_response=False, lifecycle_write=None):
    if getattr(response, 'history', ()):
        raise PlanTransportError('redirect_rejected')
    if response.status_code == 401:
        raise PlanTransportError('app_authentication_rejected')
    if response.status_code == 403:
        raise PlanTransportError('permission_required')
    if type(response.status_code) is not int or response.status_code != 200:
        raise PlanTransportError('http_result_unverified')
    if type(response.content) is not bytes or not 1 <= len(response.content) <= 524288:
        raise PlanTransportError('response_shape_unverified')
    try:
        body = parse_json_exact(response.content)
    except Exception:
        raise PlanTransportError('response_shape_unverified') from None
    if not isinstance(body, dict):
        raise PlanTransportError('response_shape_unverified')
    if type(body.get('code')) is int and body['code'] == 401:
        raise PlanTransportError('app_authentication_rejected')
    if body.get('subCode') == 'URL_NO_PERMISSION' or body.get('code') in (403, 3500060):
        raise PlanTransportError('permission_required')
    if lifecycle_write and type(body.get('needCheck')) is int and body['needCheck'] == 1:
        raise PlanTransportError('mes_confirmation_required')
    permissions = body.get('fieldPermission')
    if (lifecycle_write == 'finish' and type(body.get('code')) is int and body['code'] == 1500159
            and (body.get('needCheck') is None or type(body['needCheck']) is int and body['needCheck'] == 0)
            and (permissions is None or isinstance(permissions, dict) and permissions.get('noAccess', []) == [])):
        raise PlanTransportError('material_input_required')
    # Observed ALI exact-code lookup: an absent order is a domain error,
    # not an empty page. Never accept this envelope on detail or write routes.
    missing_order = (exact_code_lookup and type(body.get('code')) is int
        and body['code'] == 200066
        and body.get('subCode') == 'MED-DOMAIN/WORK_ORDER_BASE_WORK_ORDER_NOT_FOUND'
        and body.get('data') is None
        and type(body.get('needCheck')) is int and body['needCheck'] == 0)
    if (type(body.get('code')) is not int or body['code'] != 200) and not missing_order:
        # Observed ALI import rejection (2026-10-11). Retain only a fixed
        # semantic reason, never provider text, request data or credentials.
        errors = body.get('data')
        if (create_response and type(body.get('code')) is int and body['code'] == 0
                and body.get('subCode') == 'MED-DOMAIN/IMPORT_CREATE_ERROR'
                and type(body.get('needCheck')) is int and body['needCheck'] == 0
                and body.get('fieldPermission') is None
                and isinstance(errors, list) and 1 <= len(errors) <= 500
                and all(value == '投料质量状态输入不合法' for value in errors)):
            raise PlanTransportError('input_quality_state_invalid')
        raise PlanTransportError('provider_result_rejected')
    # Successful ALI reads and import ACKs include this optional field as null.
    if body.get('needCheck') is not None and (type(body['needCheck']) is not int or body['needCheck'] != 0):
        raise PlanTransportError('write_confirmation_required')
    if permissions is not None and (not isinstance(permissions, dict)
            or permissions.get('noAccess', []) != []):
        raise PlanTransportError('field_permission_required')
    return body


class PlanMesServiceTransport:
    READ_PATHS = frozenset({LIST_PATH, BASE_PATH, INPUT_PATH, *MASTER_READ_PATHS})
    WRITE_PATHS = frozenset({CREATE_PATH, DISPATCH_PATH})
    LIFECYCLE_WRITE_KINDS = {}

    @sensitive_variables()
    def __init__(self, *, actor_id, origin=None, token_provider=None, sender=None):
        from inventory import mes
        origin = origin or mes.MES_BASE_URL
        if (origin not in ORIGINS or type(actor_id) is not int or actor_id < 1
                or token_provider is not None and not callable(token_provider)
                or sender is not None and not callable(sender)):
            raise PlanTransportError('service_configuration_required')
        self.origin, self.actor_id = origin, actor_id
        self.token_provider = token_provider or mes.get_app_access_token
        if sender is None:
            import requests
            sender = requests.post
        self.sender = sender
        self._token = None
        self._refreshed = False
        self.attempted = False
        self.dispatch_attempted = False
        self._write_machine = None

    @sensitive_variables()
    def _credential(self, *, refresh=False):
        try:
            token = self.token_provider(force_refresh=refresh)
            if (type(token) is not str or not token or any(ord(char) <= 32 or ord(char) == 127 for char in token)):
                raise ValueError()
            self._token = token
        except Exception:
            raise PlanTransportError('service_app_unavailable') from None

    @sensitive_variables()
    def _post(self, path, payload, *, write=False):
        if path not in self.READ_PATHS | self.WRITE_PATHS or write != (path in self.WRITE_PATHS):
            raise PlanTransportError('route_not_supported')
        if write and (not writes_enabled() or not machine_allowed(self._write_machine)):
            raise WorkflowConflict('MES plan writer is disabled.')
        if self._token is None:
            self._credential()
        for attempt in range(2):
            try:
                response = self.sender(self.origin + ROUTE_BASE + path,
                    params={'access_token': self._token}, data=encode_exact_json(payload),
                    headers={'Content-Type': 'application/json'}, timeout=(3, 15 if write else 7),
                    allow_redirects=False)
                return _body(response, lifecycle_write=self.LIFECYCLE_WRITE_KINDS.get(path) if write else None,
                    create_response=(path == CREATE_PATH), exact_code_lookup=(path == LIST_PATH
                    and type(payload.get('exactWorkOrderCode')) is str
                    and bool(payload['exactWorkOrderCode'].strip())))
            except PlanTransportError as error:
                # Reads may refresh an explicitly rejected token once. Every
                # write attempt is fenced; no automatic write retry, even 401.
                if write or error.code != 'app_authentication_rejected' or self._refreshed or attempt == 1:
                    raise
                self._refreshed = True
                self._credential(refresh=True)
            except WorkflowConflict:
                raise
            except Exception:
                raise PlanTransportError('result_unverified') from None
        raise PlanTransportError('app_authentication_rejected')

    def find_by_code(self, code):
        body = self._post(LIST_PATH, {'exactWorkOrderCode': code, 'page': 1, 'size': 25})
        if body['code'] == 200066:
            return None
        node = body.get('data')
        if (not isinstance(node, dict) or type(node.get('total')) is not int or node['total'] not in (0, 1)
                or type(node.get('page')) is not int or node['page'] != 1
                or not isinstance(node.get('list'), list) or len(node['list']) != node['total']):
            raise PlanTransportError('exact_code_lookup_unverified')
        if not node['list']:
            return None
        row = node['list'][0]
        if not isinstance(row, dict) or row.get('workOrderCode') != code:
            raise PlanTransportError('exact_code_lookup_unverified')
        return _identifier(row.get('workOrderId'))

    def read_base(self, code, work_order_id):
        body = self._post(BASE_PATH, {'workOrderCode': code,
            'workOrderId': mes_id(work_order_id), 'warehouseFlag': False})
        value = body.get('data')
        if (not isinstance(value, dict) or value.get('code') != code
                or _identifier(value.get('id')) != work_order_id):
            raise PlanTransportError('base_readback_unverified')
        return value

    def send_create(self, contract):
        if (self.attempted or contract.get('path') != CREATE_PATH
                or contract.get('authentication') != 'service_app' or not writes_enabled()
                or not machine_allowed(contract.get('daily_machine'))
                or contract.get('payload', {}).get('resourceCode') != contract.get('daily_machine')):
            raise WorkflowConflict('Create replay or disabled writer.')
        self.attempted = True
        self._write_machine = contract['daily_machine']
        # Import data/id is optional in the official contract; exact code
        # lookup supplies the durable MES identity independently of the ACK.
        return self._post(CREATE_PATH, contract['payload'], write=True)

    def send_dispatch(self, payload, machine_name):
        if self.dispatch_attempted or not writes_enabled() or not machine_allowed(machine_name):
            raise WorkflowConflict('Dispatch replay or disabled pilot.')
        self.dispatch_attempted = True
        self._write_machine = machine_name
        return self._post(DISPATCH_PATH, payload, write=True)

    def read_inputs(self, code, work_order_id):
        return self._post(INPUT_PATH, {'workOrderCode': code,
            'workOrderId': mes_id(work_order_id), 'warehouseFlag': False}).get('data')

    def verify_input_quality_defaults(self, intent):
        """Omission is allowed only while each selected material keeps the approval."""
        sources = [row for row in intent['setup']['inputs'] if 'feeding_control' in row]
        expected = {row['material_code']: row for row in sources}
        if not 1 <= len(sources) <= 20 or len(expected) != len(sources):
            raise PlanTransportError('input_quality_default_unverified')
        rows = self._post('/material/open/v2/material/_list_by_codes',
            {'codes': list(expected), 'queryFieldList': [1, 10]}, write=False).get('data')
        try:
            if not isinstance(rows, list) or len(rows) != len(expected):
                raise ValueError()
            for row in rows:
                base, feed = row['baseInfo'], row['feedInfo']
                source = expected.pop(base['code'])
                states = feed['qcStatus']
                wanted = approved_quality_states(source['feeding_control'].get('inputQcState'))
                if (not isinstance(states, list) or any(type(item['code']) is not int for item in states)
                        or sorted(item['code'] for item in states) != wanted or wanted != [1, 2]
                        or _identifier(base['id']) != source['material_id']
                        or _identifier(feed['materialId']) != source['material_id']
                        or type(base['enableFlag']['code']) is not int or base['enableFlag']['code'] != 1):
                    raise ValueError()
        except (KeyError, TypeError, ValueError, PlanTransportError):
            raise PlanTransportError('input_quality_default_unverified') from None


def _current(req):
    if req.operation != 'create' or req.blockers or observed_identity(req.work_order):
        raise WorkflowConflict('Request cannot be created.')
    if latest_request(req.work_order).pk != req.pk or has_other_unresolved_attempt(req):
        raise WorkflowConflict('Only the latest resolved request may be prepared for creation.')
    if payload_was_attempted(req.work_order, req.contract):
        raise WorkflowConflict('This provider payload was already attempted.')
    if digest(req.work_order.approved_snapshot) != digest(req.intent):
        raise WorkflowConflict('Stale work order snapshot.')
    if req.intent.get('setup', {}).get('resource_code') != req.intent.get('machine_name'):
        raise WorkflowConflict('Resource must match the daily pilot machine.')
    for uid, version in req.intent['versions'].items():
        plan = ProductionPlan.objects.filter(work_uid=uid, work_version=version).first()
        revision = PlanWorkRevision.objects.filter(work_id=uid, version=version, work__active=True).first()
        if plan is None or not revision_matches_plan(revision, plan):
            raise WorkflowConflict('Stale plan version.')
    for approval_id in req.intent['approval_ids']:
        approval = PlanMaterialApproval.objects.select_related('revision').get(pk=approval_id)
        if (approval.revision.approvals.order_by('-id').first().pk != approval_id
                or req.intent['versions'].get(str(approval.revision.work_id)) != approval.revision.version):
            raise WorkflowConflict('Material approval changed.')
    contract, blockers = build_contract(req.work_order, req.intent)
    if blockers or not hmac.compare_digest(digest(contract), digest(req.contract)):
        raise WorkflowConflict('Request contract changed; prepare the current version.')


def _claim(uid, actor_id, *, creation=False, reservation_id=None):
    if connection.in_atomic_block:
        raise WorkflowConflict('Reservation must commit before provider IO.')
    with transaction.atomic():
        req = PlanMesRequest.objects.select_related('work_order').get(uid=uid)
        lock_type(req.work_order.plan_type)
        req = PlanMesRequest.objects.select_for_update().select_related('work_order').get(uid=uid)
        if not writes_enabled():
            raise WorkflowConflict('MES plan writer is disabled.')
        if req.intent.get('daily_order') is not True or not machine_allowed(req.intent.get('machine_name')):
            raise WorkflowConflict('Daily pilot machine required.')
        actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first()
        if actor is None or not user_can_edit_plan(actor, req.work_order.plan_type):
            raise WorkflowConflict('Current plan editor required.')
        states = ('checking',) if creation else ('disabled', 'prepared', 'failed')
        if req.state not in states or req.attempt != 0:
            raise WorkflowConflict('Request cannot be replayed.')
        if creation:
            checking = req.events.filter(state='checking', evidence__create_reserved=False).order_by('-id').first()
            if checking is None or checking.pk != reservation_id:
                raise WorkflowConflict('Lookup reservation changed.')
        _current(req)
        req.state = 'sending' if creation else 'checking'
        if creation:
            req.attempt = 1
        req.save(update_fields=['state', 'attempt', 'updated_at'])
        event = PlanMesRequestEvent.objects.create(request=req, state=req.state,
            evidence={'actor_id': actor_id, 'authentication': 'service_app', 'create_reserved': creation})
        req._reservation_id = reservation_id if creation else event.pk
        return req


def _finish(req, transport, state, *, mes_id_value='', blockers=None, base=None, outcome=None):
    blockers = blockers or []
    evidence = {'actor_id': transport.actor_id, 'authentication': 'service_app',
        'outcome': outcome or state, 'mes_id': mes_id_value,
        'blockers': blockers, 'verified_scope': 'base_creation', 'material_assignment_verified': False,
        'production_totals_verified': False, 'checked_at': timezone.now().isoformat()}
    if base is not None:
        evidence['base'] = {key: base.get(key) for key in ('code', 'plannedStartTime', 'plannedFinishTime', 'status')}
        evidence['base']['assignment_codes'] = {key: (base.get(key) or {}).get('code')
            if isinstance(base.get(key), dict) else None
            for key in ('productionDepartment', 'planningDepartment', 'planningUser')}
    with transaction.atomic():
        lock_type(req.work_order.plan_type)
        current = PlanMesRequest.objects.select_for_update().select_related('work_order').get(pk=req.pk)
        stale = latest_request(current.work_order).pk != current.pk
        reservation_id = getattr(req, '_reservation_id', None)
        if reservation_id is not None:
            checking = current.events.filter(state='checking', evidence__create_reserved=False).order_by('-id').first()
            stale = stale or checking is None or checking.pk != reservation_id
        stale = stale or req.attempt == 0 and current.attempt == 1
        if stale:
            # A stale result cannot finish the successor, but a discovered ID
            # must survive and block its write reservation. Never discard it.
            if mes_id_value:
                if current.state not in ('created', 'already_exists'):
                    current.state = 'review'
                    current.save(update_fields=['state', 'updated_at'])
                evidence.update(outcome='earlier_request_identity_observed',
                    blockers=['existing_code_snapshot_mismatch'])
                PlanMesRequestEvent.objects.create(request=current, state='review', evidence=evidence)
            return public_result(current)
        # A late failed lookup must not erase a concurrently recorded success.
        if current.state in ('created', 'already_exists'):
            return public_result(current)
        if not mes_id_value and observed_identity(current.work_order):
            return public_result(current)
        if state == 'rejected':
            # A delayed absence must never erase an ID already observed by
            # another read, including a review outcome with no order.mes_id.
            if current.state == 'review':
                return public_result(current)
            if known_quality_rejection(current):
                blockers = ['input_quality_state_invalid']
                evidence.update(outcome='provider_validation_rejected_and_code_absent',
                    blockers=blockers, exact_code_absent=True)
            else:
                state = 'uncertain'
                evidence['outcome'] = state
        if state in ('created', 'already_exists'):
            order = current.work_order
            if order.mes_id and order.mes_id != mes_id_value:
                state, blockers = 'review', ['work_order_id_mismatch']
                evidence.update(outcome='review', blockers=blockers)
            else:
                order.mes_id = mes_id_value
                order.save(update_fields=['mes_id'])
        current.state = state
        current.save(update_fields=['state', 'updated_at'])
        PlanMesRequestEvent.objects.create(request=current, state=state, evidence=evidence)
        return public_result(current)


def public_result(req):
    event = req.events.order_by('-id').first()
    evidence = event.evidence if event else {}
    return {'uid': str(req.uid), 'work_order_code': req.work_order.code, 'state': req.state,
        'mes_id': req.work_order.mes_id or evidence.get('mes_id', ''), 'attempt': req.attempt,
        'blockers': evidence.get('blockers', req.blockers),
        'dispatch_state': req.work_order.dispatch_state,
        'dispatch_attempt': req.work_order.dispatch_attempt,
        'dispatch_blockers': req.work_order.dispatch_evidence.get('blockers', []),
        'verified_scope': evidence.get('verified_scope'), 'material_assignment_verified': False}


def _feeding_matches(intent, payload, actual):
    """Compare the explicit single-line controls, bound to every approved input."""
    def number(value):
        if type(value) not in (str, int, Decimal):
            raise ValueError()
        result = Decimal(value)
        if not result.is_finite():
            raise ValueError()
        return result

    def integer(value, expected):
        return type(value) is int and value == expected

    try:
        expected_rows = payload['inputMaterialOpenV2COs']
        if not isinstance(actual, list) or len(actual) != len(expected_rows):
            return False
        remaining = {row['material_code']: row for row in intent['setup']['inputs']}
        expected = {row['materialCode']: row for row in expected_rows}
        for row in actual:
            material = row['material']['baseInfo']
            code = material['code']
            source, sent = remaining.pop(code), expected[code]
            control, = row['bomFeedingControls']
            wanted, = sent['inputMaterialControlOpenCOs']
            if not (_identifier(row['materialId']) == source['material_id']
                    == _identifier(material['id'])
                    and integer(row['seq'], int(sent['seq']))
                    and _identifier(row['unitId']) == source['unit_id']
                    and row['unitName'] == source['unit_name']
                    and number(row['inputAmountNumerator']) == number(source['numerator'])
                    and number(row['inputAmountDenominator']) == number(source['denominator'])
                    and row['inputProcessNum'] == intent['setup']['process_num']
                    and integer(row['specificProcessInput'], 1)
                    and integer(control['lineSeq'], int(wanted['lineSeq']))
                    and number(control['inputAmountNumerator']) == number(wanted['inputAmountNumerator'])
                    and number(control['inputAmountDenominator']) == 1
                    and integer(control['inputMaterialControl'], wanted['feedFlag'])
                    and integer(control['backFlush'], wanted['backFlush'])
                    and integer(control['inputBoundType']['code'], wanted['limit'])
                    and integer(control['feedType']['code'], 0)
                    and all(control[key] is None for key in ('inputUpperLimit', 'inputLowerLimit',
                        'inputUpperLimitRatio', 'inputLowerLimitRatio', 'singleFeedMaterialAmount',
                        'inputSopControlId', 'inputSopControlDTO'))):
                return False
            states = control['inputQcState']
            approved_states = approved_quality_states(source['feeding_control'].get('inputQcState'))
            if (not isinstance(states, list) or any(type(x['code']) is not int for x in states)
                    or approved_states is None or sorted(x['code'] for x in states) != approved_states):
                return False
        return not remaining
    except (KeyError, TypeError, ValueError, InvalidOperation, PlanTransportError):
        return False


def _observe(req, transport, *, existed=False, known_id=None):
    found = known_id or transport.find_by_code(req.work_order.code)
    if found is None:
        return _finish(req, transport, 'rejected' if req.attempt else 'failed',
            blockers=['code_not_observed_recheck_required'])
    # Persist positive identity before any fallible detail IO. A crash, detail
    # error or delayed absent response cannot turn this into a safe-to-retry miss.
    _finish(req, transport, 'review', mes_id_value=found, blockers=['existing_code_readback_pending'])
    try:
        return _observe_found(req, transport, found, existed=existed)
    except PlanTransportError as error:
        return _finish(req, transport, 'review', mes_id_value=found, blockers=[error.code])


def _observe_found(req, transport, found, *, existed):
    base = transport.read_base(req.work_order.code, found)
    payload = req.contract['payload']
    status = base.get('status')
    # Old persisted contracts did not send these fields; read them according to
    # their original contract, while new creates must verify each assignment.
    assignment_mismatch = any(key + 'Code' in payload and (
        not isinstance(base.get(key), dict) or base[key].get('code') != payload[key + 'Code'])
        for key in ('productionDepartment', 'planningDepartment', 'planningUser'))
    if (base.get('plannedStartTime') != payload['planStartTime']
            or base.get('plannedFinishTime') != payload['planFinishTime']
            or not isinstance(status, dict) or type(status.get('code')) is not int
            or status['code'] not in range(6) or assignment_mismatch):
        return _finish(req, transport, 'review', mes_id_value=found,
            blockers=['existing_code_snapshot_mismatch'], base=base)
    if any('inputMaterialControlOpenCOs' in row for row in payload['inputMaterialOpenV2COs']):
        inputs = transport.read_inputs(req.work_order.code, found)
        after = transport.read_base(req.work_order.code, found)
        if (base != after or type(base.get('updatedAt')) is not int or base['updatedAt'] <= 0
                or not _feeding_matches(req.intent, payload, inputs)):
            return _finish(req, transport, 'review', mes_id_value=found,
                blockers=['feeding_control_snapshot_mismatch'], base=base)
    return _finish(req, transport, 'already_exists' if existed else 'created', mes_id_value=found, base=base)


def dispatch_service_create(request_uid, transport):
    if type(transport) is not PlanMesServiceTransport:
        raise WorkflowConflict('Service APP transport required.')
    req = _claim(request_uid, transport.actor_id)
    try:
        found = transport.find_by_code(req.work_order.code)
    except PlanTransportError as error:
        return _finish(req, transport, 'failed', blockers=[error.code])
    if found is not None:
        try:
            return _observe(req, transport, existed=True, known_id=found)
        except PlanTransportError as error:
            return _finish(req, transport, 'review', mes_id_value=found, blockers=[error.code])
    if req.intent['setup'].get('bom_source'):
        from .plan_bom import validate_source, resolve_inputs
        from rest_framework.exceptions import ValidationError
        try:
            fresh = validate_source(req.intent['setup']['bom_source'], transport.actor_id)
            approved = req.intent['setup']['inputs']
            resolved = resolve_inputs(fresh, [{'source_row_id': row['source_row_id'],
                'material_code': row['material_code'],
                **({'numerator': row['numerator']} if row.get('replaceable') is True else {})}
                for row in approved], transport.actor_id)
            fields = ('source_row_id', 'material_id', 'material_code', 'material_version',
                      'unit_id', 'unit_name', 'numerator', 'denominator', 'feeding_control')
            if ([{key: row[key] for key in fields} for row in resolved]
                    != [{key: row[key] for key in fields} for row in approved]):
                raise WorkflowConflict('mes_bom_replacement_changed')
        except (PlanTransportError, WorkflowConflict, ValidationError):
            return _finish(req, transport, 'failed', blockers=['mes_bom_changed_or_unavailable'])
    if req.contract.get('input_quality_source') == 'material_definition':
        try:
            transport.verify_input_quality_defaults(req.intent)
        except PlanTransportError:
            return _finish(req, transport, 'failed', blockers=['input_quality_default_unverified'])
    try:
        req = _claim(req.uid, transport.actor_id, creation=True, reservation_id=req._reservation_id)
    except WorkflowConflict:
        return _finish(req, transport, 'failed', blockers=['current_approval_or_plan_required'])
    try:
        transport.send_create(req.contract)
    except (PlanTransportError, WorkflowConflict) as error:
        if getattr(error, 'code', '') in ('write_confirmation_required', 'field_permission_required'):
            return _finish(req, transport, 'review', blockers=[error.code])
        if getattr(error, 'code', '') in ('permission_required', 'provider_result_rejected', 'input_quality_state_invalid',
                'app_authentication_rejected', 'service_app_unavailable'):
            return _finish(req, transport, 'failed', blockers=[error.code])
        _finish(req, transport, 'uncertain', blockers=[getattr(error, 'code', 'readback_required')])
    try:
        return _observe(req, transport)
    except PlanTransportError as error:
        return _finish(req, transport, 'uncertain', blockers=[error.code, 'readback_required'])


def dispatch_service_batch(request_uids, transport_factory):
    if (not isinstance(request_uids, list) or not 1 <= len(request_uids) <= CREATE_REQUEST_LIMIT
            or not callable(transport_factory)):
        raise WorkflowConflict(f'Send 1–{CREATE_REQUEST_LIMIT} distinct prepared requests per HTTP request.')
    try:
        values = [str(uuid.UUID(value)) for value in request_uids if type(value) is str]
    except ValueError:
        raise WorkflowConflict('Invalid request UID.') from None
    if len(values) != len(request_uids) or len(set(values)) != len(values):
        raise WorkflowConflict('Duplicate or invalid request UID.')
    results = []
    for uid in values:
        try:
            from .plan_daily_dispatch import dispatch_daily_order
            transport = transport_factory(uid)
            req = PlanMesRequest.objects.select_related('work_order').get(uid=uid)
            result = public_result(req) if req.state in ('created', 'already_exists') else dispatch_service_create(uid, transport)
            if result['state'] in ('created', 'already_exists'):
                try:
                    result = dispatch_daily_order(uid, transport)
                except (WorkflowConflict, PlanTransportError):
                    req.refresh_from_db()
                    result = {**public_result(req), 'dispatch_blockers': ['current_daily_pilot_required']}
        except (WorkflowConflict, PlanTransportError, PlanMesRequest.DoesNotExist):
            result = {'uid': uid, 'state': 'blocked', 'mes_id': '', 'blockers': ['request_scope_or_replay_rejected']}
        results.append(result)
    return results


def recheck_service_creation(request_uid, transport):
    from .plan_daily_dispatch import DISPATCH_READBACK_STATES, recheck_daily_dispatch
    checking = PlanMesRequestEvent.objects.filter(request_id=OuterRef('pk'), state='checking',
        evidence__create_reserved=False).order_by('-id').values('pk')[:1]
    # Pin state, attempt and lookup generation in one DB snapshot before IO.
    req = PlanMesRequest.objects.select_related('work_order').annotate(
        _reservation_id=Subquery(checking)).get(uid=request_uid)
    if latest_request(req.work_order).pk != req.pk:
        raise WorkflowConflict('Only the latest request can be rechecked.')
    if req.state in ('created', 'already_exists') and req.work_order.dispatch_state in DISPATCH_READBACK_STATES:
        return recheck_daily_dispatch(request_uid, transport)
    if req.operation != 'create' or req.state not in READBACK_STATES:
        raise WorkflowConflict('Only unresolved creation requests can be rechecked.')
    if req.contract.get('authentication') != 'service_app':
        return {'uid': str(req.uid), 'state': req.state, 'mes_id': req.work_order.mes_id,
            'blockers': ['current_service_contract_required']}
    try:
        return _observe(req, transport, existed=req.attempt == 0)
    except PlanTransportError as error:
        return _finish(req, transport, req.state, blockers=[error.code, 'readback_required'])
