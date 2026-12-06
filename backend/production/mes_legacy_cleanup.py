"""One-time, operator-invoked legacy ZS cleanup. No cron, web route or DB writes.

The 2026-12-06 authorization is fixed to the reviewed A3 manifest's 162 orders.
A reviewed current-state dry-run digest fences apply. Tasks are finalized by
state first, then fully final work orders close, even if task processing stopped.
Each write is sent once and verified through direct detail afterwards.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import monotonic, sleep
from zoneinfo import ZoneInfo

from .mes_task_reader import read_task_pages

TASK_LIST = '/mfg/open/v1/produce_task/_list'
TASK_DETAIL = '/mfg/open/v2/produce_task/_detail'
BASE_LIST = '/med/open/v2/work_order/base/_list'
BASE_DETAIL = '/med/open/v2/work_order/base/_detail'
CLOSE = '/med/open/v2/work_order/batch_close'
FINISH = '/mfg/open/v2/produce_task/_finish'
CANCEL = '/mfg/open/v1/produce_task/_cancel'
RESUME = '/mfg/open/v2/produce_task/_resume'
REVERSE_CLOSE = '/med/open/v2/work_order/batch_reverse_close'
REASON = 'WJ 일일 工单 전환 전 정리'
CUTOFF = '2026-09-01'
SHANGHAI = ZoneInfo('Asia/Shanghai')
BATCH_SIZE = 30
MES_CALL_INTERVAL_SECONDS = 0.15
MES_READ_TIMEOUT = (15, 30)
MES_CLOSE_TIMEOUT = (15, 60)
TASK_LIST_TIME_BUDGET_SECONDS = 600
READ_RETRY_DELAYS = (1, 3)
READ_PHASES = {TASK_LIST: 'task_list', TASK_DETAIL: 'task_detail', BASE_DETAIL: 'base_detail', BASE_LIST: 'base_list'}
WRITE_PHASES = {CLOSE: 'close', FINISH: 'finish', CANCEL: 'cancel', RESUME: 'resume'}
FAILURE_REASON_MAX_LENGTH = 200
SCOPE_PATH = Path(__file__).with_name('fixtures') / 'legacy_cleanup_scope_20261206.json'
SCOPE_DIGEST = '026b185eb4532bb6c72048af9b8dbe8746277d1e6653952f7e2023c81284e75b'
TASK_IDENTITY_FIELDS = ('task_id', 'task_code', 'work_order_code', 'part_no', 'process_code')


def action_for_status(value):
    require(type(value) is int and value in (1, 2, 3, 4, 5), 'unknown_task_status')
    return {1: 'cancel', 2: 'finish', 3: 'resume_finish', 4: 'none', 5: 'none'}[value]


class CleanupBlocked(ValueError):
    """Fixed diagnostic codes only; never expose a provider exception or token."""


class CleanupConnectTimeout(CleanupBlocked):
    """No connection was established; distinct from an uncertain read timeout."""


class CleanupRejected(CleanupBlocked):
    """Explicit provider rejection with bounded, sanitized diagnostic fields."""

    def __init__(self, reason, fields):
        super().__init__(reason)
        self.fields = fields


def require(condition, code):
    if not condition:
        raise CleanupBlocked(code)


def text(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 200
            and not any(ord(c) < 32 for c in value), 'invalid_identity')
    return value.strip()


def identifier(value):
    require(type(value) in (str, int) and re.fullmatch(r'[1-9][0-9]{0,19}', str(value)), 'invalid_id')
    return str(value)


def status(value):
    value = value.get('code') if isinstance(value, dict) else value
    require(type(value) is int and value in range(6), 'unknown_status')
    return value


def envelope(payload):
    require(not isinstance(payload, dict) or payload.get('code') != 3500060, 'no_permission')
    require(isinstance(payload, dict) and type(payload.get('code')) is int
            and payload['code'] == 200, 'mes_read_rejected')
    require(payload.get('needCheck') is None or type(payload['needCheck']) is int
            and payload['needCheck'] == 0, 'mes_confirmation_required')
    permissions = payload.get('fieldPermission')
    require(permissions is None or isinstance(permissions, dict)
            and permissions.get('noAccess', []) == [], 'mes_field_permission')
    return payload.get('data')


def date_text(value):
    if value is None:
        return None
    require(type(value) is int and 0 < value < 4_102_444_800_000, 'invalid_order_date')
    return datetime.fromtimestamp(value / 1000, SHANGHAI).isoformat()


def task(row):
    require(isinstance(row, dict), 'invalid_task')
    task_status = status(row.get('taskStatus'))
    require(task_status in (1, 2, 3, 4, 5), 'unknown_task_status')
    progress = row.get('progressReportOpenVO')
    progress = progress if isinstance(progress, dict) else row
    material = progress.get('materialInfo') or {}
    base = material.get('baseInfo') or {}
    part = base.get('code') or row.get('mainMaterialCode')
    amount = progress.get('alreadyReportedAmount', row.get('reportAmount'))
    amount = amount.get('amount') if isinstance(amount, dict) else None
    if amount is not None:
        try:
            amount = Decimal(str(amount))
            require(amount.is_finite() and amount >= 0, 'invalid_reported_quantity')
            amount = format(amount, 'f')
        except InvalidOperation:
            raise CleanupBlocked('invalid_reported_quantity') from None
    return {
        'task_id': identifier(row.get('taskId')), 'task_code': text(row.get('taskCode')),
        'work_order_code': text(row.get('workOrderCode') or row.get('relatedWorkOrderCode')),
        'process_code': text(row.get('processCode')), 'status': task_status,
        'part_no': text(part) if part else None, 'reported_quantity': amount,
        'action': action_for_status(task_status),
    }


def read_tasks(send, *, order_id=None):
    filters = {'workOrderIdList': [int(order_id)]} if order_id else {'taskStatusList': [1, 2, 3]}
    read_error = None

    def fetch(page, size):
        nonlocal read_error
        try:
            payload = send(TASK_LIST, {**filters, 'page': page, 'size': size})
            envelope(payload)
        except CleanupBlocked as error:
            # The shared pager deliberately redacts arbitrary exceptions. Preserve
            # only this module's already-sanitized diagnostic, never raw messages.
            read_error = error
            raise
        return payload

    # Live 100-row responses exceed the exact JSON reader's 512,000-byte bound.
    # Keep the response bound intact and page in 40-row batches instead.
    rows, complete, warnings = read_task_pages(fetch, size=40,
        max_pages=5 if order_id else 20, time_budget=TASK_LIST_TIME_BUDGET_SECONDS)
    if read_error is not None:
        raise read_error
    require(complete, warnings[0] if warnings else 'incomplete_task_list')
    return sorted((task(row) for row in rows), key=lambda row: row['task_id'])


def read_order(send, code, *, with_updated_at=False):
    data = envelope(send(BASE_DETAIL, {'workOrderCode': code, 'warehouseFlag': False}))
    require(isinstance(data, dict) and data.get('code') == code, 'order_identity_changed')
    order = {
        'work_order_id': identifier(data.get('id')), 'work_order_code': code,
        'status': status(data.get('status')), 'created_at': date_text(data.get('createdAt')),
        'planned_start': date_text(data.get('plannedStartTime')),
    }
    if with_updated_at:
        order['updated_at'] = date_text(data.get('updatedAt'))
    return order


def old_order(order):
    dates = [order[key] for key in ('created_at', 'planned_start') if order[key] is not None]
    require(bool(dates), 'missing_order_date')
    # Both known dates must be old: an old planned start cannot hide a new order.
    return all(value[:10] < CUTOFF for value in dates)


def read_group(send, code, *, expected_id=None):
    order = read_order(send, code)
    if expected_id is not None:
        require(order['work_order_id'] == expected_id, 'order_outside_scope')
    tasks = read_tasks(send, order_id=order['work_order_id'])
    require(tasks and all(row['work_order_code'] == code for row in tasks), 'order_tasks_mismatch')
    return {**order, 'tasks': tasks}


def read_task_state(send, expected, order_id):
    """The list is search-index backed; lifecycle verification uses direct detail."""
    row = envelope(send(TASK_DETAIL, {'taskId': int(expected['task_id'])}))
    require(isinstance(row, dict), 'invalid_task_detail')
    require(identifier(row.get('taskId')) == expected['task_id']
            and row.get('taskCode') == expected['task_code']
            and identifier(row.get('relatedWorkOrderId')) == order_id
            and row.get('relatedWorkOrderCode') == expected['work_order_code'], 'task_identity_changed')
    current = status(row.get('taskStatus'))
    require(current in (1, 2, 3, 4, 5), 'unknown_task_status')
    material = row.get('workOrderMainOutputMaterial')
    require(isinstance(material, dict) and expected['part_no'] is not None
            and material.get('code') == expected['part_no'], 'task_part_changed')
    process = row.get('relatedProcessCode', row.get('processCode'))
    require(process == expected['process_code'], 'task_process_changed')
    if row.get('processCode') is not None:
        require(row['processCode'] == expected['process_code'], 'task_process_changed')
    return {'task_id': expected['task_id'], 'task_code': expected['task_code'],
            'work_order_id': order_id, 'work_order_code': expected['work_order_code'], 'status': current}


def digest(orders):
    encoded = json.dumps(orders, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


def plan_digest(orders, force_finish=False):
    require(type(force_finish) is bool, 'invalid_force_finish')
    return digest({'orders': orders, 'force_finish': force_finish})


def load_scope():
    """Only this checked-in, digest-verified A3 manifest authorizes an order."""
    try:
        source = json.loads(SCOPE_PATH.read_text())
        orders = source['orders']
        require(source['source_digest'] == SCOPE_DIGEST
                and hmac.compare_digest(digest(orders), SCOPE_DIGEST), 'scope_digest_mismatch')
        require(len(orders) == 162 and len({o['work_order_code'] for o in orders}) == 162
                and len({o['work_order_id'] for o in orders}) == 162, 'invalid_scope')
        require(sum(len(o['tasks']) for o in orders) == 162
                and len({t['task_id'] for o in orders for t in o['tasks']}) == 162, 'invalid_scope')
        return orders
    except CleanupBlocked:
        raise
    except (OSError, ValueError, KeyError, TypeError):
        raise CleanupBlocked('scope_unavailable') from None


def _scope_identity(group, approved):
    require(group['work_order_code'] == approved['work_order_code']
            and group['work_order_id'] == approved['work_order_id'], 'order_outside_scope')
    require(not group['work_order_code'].startswith('WJ-') and old_order(group), 'order_outside_scope')
    require(group['status'] in (1, 2, 3, 4, 5), 'unknown_order_status')
    expected = {row['task_id']: row for row in approved['tasks']}
    require(len(group['tasks']) == len(expected)
            and {row['task_id'] for row in group['tasks']} == set(expected), 'task_outside_scope')
    require(all(all(row[key] == expected[row['task_id']][key] for key in TASK_IDENTITY_FIELDS)
                and row['process_code'] == 'ZS' and row['part_no'] is not None
                for row in group['tasks']), 'task_scope_identity_changed')


def _plan_counts(orders):
    tasks = [row for group in orders for row in group['tasks']]
    return {'action_counts': {action: sum(row['action'] == action for row in tasks)
                              for action in ('cancel', 'finish', 'resume_finish', 'none')},
            'state_counts': {str(state): sum(row['status'] == state for row in tasks) for state in range(1, 6)}}


def discover(send, *, force_finish=False):
    require(type(force_finish) is bool, 'invalid_force_finish')
    started = monotonic()
    scope = load_scope()
    orders, blockers = [], []
    for processed, approved in enumerate(scope, 1):
        code = approved['work_order_code']
        try:
            group = read_group(send, code, expected_id=approved['work_order_id'])
            _scope_identity(group, approved)
            # Lists can lag previous writes. Read direct states for a current plan.
            for row in group['tasks']:
                row['status'] = read_task_state(send, row, group['work_order_id'])['status']
                row['action'] = action_for_status(row['status'])
                if row['reported_quantity'] is None:
                    blockers.append({'work_order_code': code, 'task_id': row['task_id'],
                                     'reason': 'reported_quantity_unknown'})
            group['close_eligible'] = group['status'] != 5 and all(t['status'] in (4, 5) for t in group['tasks'])
            if group['status'] == 5 and any(t['status'] not in (4, 5) for t in group['tasks']):
                blockers.append({'work_order_code': code, 'reason': 'closed_order_has_open_tasks'})
            orders.append(group)
        except CleanupBlocked as error:
            blockers.append({'work_order_code': code, 'reason': str(error)})
        if processed % 20 == 0:
            print(json.dumps({'event': 'discovery_progress', 'processed': processed,
                              'total': len(scope), 'elapsed_seconds': round(monotonic() - started, 1)}),
                  file=sys.stderr, flush=True)
    return {'mode': 'dry_run', 'cutoff': CUTOFF, 'reason': REASON, 'scope_digest': SCOPE_DIGEST,
            'task_count': sum(len(group['tasks']) for group in orders), 'order_count': len(orders),
            'orders': orders, **_plan_counts(orders), 'excluded': [], 'blockers': blockers,
            'apply_allowed': not blockers, 'force_finish': force_finish,
            'digest': plan_digest(orders, force_finish), 'reverse_close_path': REVERSE_CLOSE}


def _safe_failure_reason(value):
    if not isinstance(value, str):
        return ''
    message = re.sub(r'[\x00-\x1f\x7f]', ' ', value[:4000])
    message = re.sub(r'(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>"\']+', '[redacted]', message)
    message = re.sub(r'(?i)\b(?:Bearer|Basic)\s+[^\s,;，；"\']+', '[redacted]', message)
    message = re.sub(
        r'''(?ix)\b(?:access[_-]?token|refresh[_-]?token|app[_-]?(?:token|secret|key)|
            api[_-]?key|client[_-]?secret|token|secret|password|authorization|cookie)\b
            \s*["']?\s*(?:[:=]\s*|\s+)(?:"[^"]*"|'[^']*'|[^\s,;，；]+)''',
        '[redacted]', message)
    return ' '.join(message.split())[:FAILURE_REASON_MAX_LENGTH]


def failed_reasons(payload, codes):
    data = envelope(payload)
    require(isinstance(data, dict), 'invalid_close_ack')
    entries = data.get('failResults')
    require(isinstance(entries, list), 'invalid_close_ack')
    failed = [entry.get('workOrderCode') for entry in entries if isinstance(entry, dict)]
    require(len(failed) == len(entries) and len(set(failed)) == len(failed)
            and set(failed) <= set(codes), 'invalid_close_ack')
    require(type(data.get('failAmount')) is int and data['failAmount'] == len(failed), 'invalid_close_ack')
    return {entry['workOrderCode']: _safe_failure_reason(entry.get('failedReason')) for entry in entries}


def _diagnostic(error, fallback):
    return str(error) if isinstance(error, CleanupBlocked) else fallback


def _rejection_fields(payload):
    payload = payload if isinstance(payload, dict) else {}
    code = payload.get('code')
    return {'mes_code': code if type(code) is int else None,
            'mes_sub_code': _safe_failure_reason(payload.get('subCode'))[:80],
            'mes_message': _safe_failure_reason(payload.get('message'))[:80],
            **({'mes_need_check': 1} if type(payload.get('needCheck')) is int and payload['needCheck'] == 1 else {})}


def _same_manifest_group(fresh, expected):
    # Search lists may lag our own successful finalizations. Identity, quantities,
    # dates and the set of sibling tasks must still match the reviewed manifest.
    require({key: value for key, value in fresh.items() if key not in ('tasks', 'close_eligible')} ==
            {key: value for key, value in expected.items() if key not in ('tasks', 'close_eligible')}, 'preflight_changed')
    wanted = {row['task_id']: row for row in expected['tasks']}
    require(len(fresh['tasks']) == len(wanted) and {row['task_id'] for row in fresh['tasks']} == set(wanted),
            'preflight_changed')
    for row in fresh['tasks']:
        old = wanted[row['task_id']]
        require(all(row[key] == old[key] for key in old if key not in ('status', 'action')), 'preflight_changed')
        # The immediate direct detail below, not the lagging search list,
        # fences each write's current state.


def _task_step(send, group, row, step, before, emit, expected_digest, force_finish):
    body = {'taskId': int(row['task_id'])}
    if step in ('resume', 'finish'):
        body['operateTime'] = int(datetime.now(SHANGHAI).timestamp() * 1000)
    if step == 'finish':
        body['forceFinish'] = force_finish
    emit({'event': 'task_sending', 'task_id': row['task_id'], 'task_code': row['task_code'],
          'work_order_code': row['work_order_code'], 'action': row['action'], 'step': step,
          'digest': expected_digest, 'force_finish': force_finish})
    ack, error_fields, ack_error = None, {}, None
    try:
        ack = send({'resume': RESUME, 'finish': FINISH, 'cancel': CANCEL}[step], body)
    except CleanupConnectTimeout as error:
        return {'step': step, 'outcome': 'not_sent', 'reason': str(error)}
    except CleanupRejected as error:
        error_fields, ack_error = error.fields, str(error)
    except Exception as error:
        ack_error = _diagnostic(error, 'task_result_unavailable')
    fields = error_fields or _rejection_fields(ack)
    denied = fields.get('mes_code') == 3500060 or bool(ack_error and ack_error.endswith(':no_permission'))
    need_check = fields.get('mes_need_check') == 1 or isinstance(ack, dict) and ack.get('needCheck') == 1
    rejected = denied or need_check or fields.get('mes_code') not in (None, 200)
    try:
        after = read_task_state(send, row, group['work_order_id'])
    except Exception as error:
        if need_check:
            return {'step': step, **fields, 'outcome': 'rejected', 'reason': 'mes_confirmation_required',
                    'readback_error': _diagnostic(error, 'readback_unavailable')}
        return {'step': step, **fields, 'outcome': 'uncertain',
                'reason': _diagnostic(error, 'readback_unavailable')}
    desired = {'resume': 2, 'finish': 4, 'cancel': 5}[step]
    if need_check:
        outcome, reason = 'rejected', 'mes_confirmation_required'
    elif after['status'] == desired and not (step == 'resume' and rejected):
        outcome, reason = 'confirmed', 'running_state_observed' if step == 'resume' else 'final_state_observed'
    elif rejected and after == before:
        outcome = 'rejected'
        reason = 'no_permission' if denied else 'mes_rejected'
    else:
        outcome, reason = 'uncertain', ack_error or 'task_state_unverified'
    return {'step': step, **fields, 'outcome': outcome, 'reason': reason, 'readback': after}


def _finalize_task(send, group, row, emit, expected_digest, force_finish):
    result = {key: row[key] for key in ('task_id', 'task_code', 'work_order_code', 'action')}
    result['status_before'] = row['status']
    try:
        # Quantity is recorded, not used to choose cancel/finish. Still recheck
        # an irreversible cancel against the reviewed non-null report evidence.
        if row['action'] == 'cancel':
            current = read_tasks(send, order_id=group['work_order_id'])
            matching = [item for item in current if item['task_id'] == row['task_id']]
            require(len(matching) == 1 and all(matching[0][key] == row[key]
                    for key in (*TASK_IDENTITY_FIELDS, 'reported_quantity')), 'preflight_changed')
        before = read_task_state(send, row, group['work_order_id'])
        require(before['status'] == row['status'] and row['status'] in (1, 2, 3)
                and action_for_status(before['status']) == row['action'], 'preflight_changed')
    except Exception as error:
        return {**result, 'outcome': 'blocked', 'reason': _diagnostic(error, 'preflight_changed_or_unavailable')}
    steps = ('resume', 'finish') if row['action'] == 'resume_finish' else (row['action'],)
    step_results = []
    for step in steps:
        observed = _task_step(send, group, row, step, before, emit, expected_digest, force_finish)
        step_results.append(observed)
        if observed['outcome'] != 'confirmed':
            break
        before = observed['readback']
    return {**result, **{key: value for key, value in observed.items() if key != 'step'},
            'step_results': step_results}


def _close_groups(send, orders, emit, expected_digest, *, allowed_codes=None):
    results = []
    for offset in range(0, len(orders), BATCH_SIZE):
        batch, eligible = orders[offset:offset + BATCH_SIZE], []
        for before in batch:
            try:
                fresh = read_group(send, before['work_order_code'], expected_id=before['work_order_id'])
                _scope_identity(fresh, before)
                expected = {row['task_id']: row for row in before['tasks']}
                require(all(row['reported_quantity'] is not None
                            and row['reported_quantity'] == expected[row['task_id']]['reported_quantity']
                            for row in fresh['tasks']), 'preflight_changed')
                states = [read_task_state(send, row, fresh['work_order_id']) for row in fresh['tasks']]
                final = all(row['status'] in (4, 5) for row in states)
                if fresh['status'] == 5 and final:
                    result = {'work_order_code': fresh['work_order_code'], 'outcome': 'already_closed',
                              'reason': 'already_closed', 'task_states': states}
                elif allowed_codes is not None and fresh['work_order_code'] not in allowed_codes:
                    result = {'work_order_code': fresh['work_order_code'], 'outcome': 'not_attempted',
                              'reason': 'max_tasks', 'task_states': states}
                elif not final:
                    result = {'work_order_code': fresh['work_order_code'], 'outcome': 'skipped_tasks_not_final',
                              'reason': 'skipped_tasks_not_final', 'task_states': states}
                else:
                    eligible.append((fresh, states))
                    continue
            except Exception as error:
                result = {'work_order_code': before['work_order_code'], 'outcome': 'blocked',
                          'reason': _diagnostic(error, 'preflight_changed_or_unavailable')}
            results.append(result); emit({'event': 'order_result', **result})
        if not eligible:
            continue
        codes = [group['work_order_code'] for group, _ in eligible]
        emit({'event': 'batch_sending', 'work_order_codes': codes, 'digest': expected_digest})
        failed, ack_error = {}, None
        try:
            failed = failed_reasons(send(CLOSE, {'workOrderCodeList': codes, 'operateReason': REASON}), codes)
        except CleanupConnectTimeout as error:
            for group, _ in eligible:
                result = {'work_order_code': group['work_order_code'], 'outcome': 'not_sent', 'reason': str(error)}
                results.append(result); emit({'event': 'order_result', **result})
            break
        except Exception as error:
            ack_error = _diagnostic(error, 'close_result_unavailable')
        uncertain = False
        for before, states_before in eligible:
            code, after, readback_error = before['work_order_code'], None, None
            try:
                after = read_order(send, code)
                require(after['work_order_id'] == before['work_order_id'], 'order_identity_changed')
                states = [read_task_state(send, row, before['work_order_id']) for row in before['tasks']]
                unchanged = after == {key: value for key, value in before.items() if key != 'tasks'} and states == states_before
                closed = after['status'] == 5 and all(row['status'] in (4, 5) for row in states)
                after['task_states'] = states
            except Exception as error:
                closed, unchanged = False, False
                readback_error = _diagnostic(error, 'readback_unavailable')
            outcome = 'confirmed' if closed else 'rejected' if code in failed and unchanged else 'uncertain'
            result = {'work_order_code': code, 'work_order_id': before['work_order_id'],
                      'status_before': before['status'], 'outcome': outcome, 'readback': after}
            if code in failed:
                result['failed_reason'] = failed[code]
            if readback_error or ack_error:
                result['reason'] = readback_error or ack_error
            results.append(result); emit({'event': 'order_result', **result})
            uncertain |= outcome == 'uncertain'
        if uncertain:
            break
    return results


def _fixed_task_preflight(send, expected):
    fresh = read_group(send, expected['work_order_code'], expected_id=expected['work_order_id'])
    _same_manifest_group(fresh, expected)


def finalize_tasks(send, orders, emit, expected_digest, *, force_finish, max_tasks, preflight,
                   batch_size=BATCH_SIZE):
    targets = [(group, row) for group in orders for row in group['tasks'] if row['action'] != 'none']
    selected = targets if max_tasks is None else targets[:max_tasks]
    selected_ids = {row['task_id'] for _, row in selected}
    task_results = [{**{key: row[key] for key in ('task_id', 'task_code', 'work_order_code', 'action')},
                     'status_before': row['status'], 'outcome': 'already_final', 'reason': 'already_final'}
                    for group in orders for row in group['tasks'] if row['action'] == 'none']
    stop_reason = None
    signature, same_rejections, started = None, 0, monotonic()
    for offset in range(0, len(selected), batch_size):
        batch = selected[offset:offset + batch_size]
        try:
            groups = {group['work_order_code']: group for group, _ in batch}
            for group in groups.values():
                preflight(send, group)
        except Exception as error:
            stop_reason = _diagnostic(error, 'preflight_changed_or_unavailable')
            for _, row in batch:
                result = {key: row[key] for key in ('task_id', 'task_code', 'work_order_code', 'action')}
                result.update(status_before=row['status'], outcome='blocked', reason=stop_reason)
                task_results.append(result); emit({'event': 'task_result', **result})
            break
        for group, row in batch:
            result = _finalize_task(send, group, row, emit, expected_digest, force_finish)
            task_results.append(result); emit({'event': 'task_result', **result})
            if result['outcome'] == 'rejected':
                current = tuple(result.get(key) for key in ('reason', 'mes_code', 'mes_sub_code', 'mes_message'))
                same_rejections = same_rejections + 1 if current == signature else 1
                signature = current
            else:
                signature, same_rejections = None, 0
            if result['outcome'] in ('uncertain', 'not_sent', 'blocked') or same_rejections >= 10:
                stop_reason = 'consecutive_rejections' if same_rejections >= 10 else result['reason']
                break
        print(json.dumps({'event': 'task_progress', 'processed': sum(row['action'] != 'none' for row in task_results), 'total': len(selected),
                          'elapsed_seconds': round(monotonic() - started, 1)}), file=sys.stderr, flush=True)
        if stop_reason:
            break
    attempted = {row['task_id'] for row in task_results}
    task_results.extend({**{key: row[key] for key in ('task_id', 'task_code', 'work_order_code', 'action')},
                         'status_before': row['status'],
                         'outcome': 'not_sent' if row['task_id'] in selected_ids else 'not_attempted',
                         'reason': 'earlier_stage_stopped' if row['task_id'] in selected_ids else 'max_tasks'}
                        for _, row in targets if row['task_id'] not in attempted)
    return task_results, stop_reason, selected, len(targets)


def apply_cleanup(send, snapshot, expected_digest, emit, *, force_finish=False, max_tasks=None):
    require(type(force_finish) is bool, 'invalid_force_finish')
    require(max_tasks is None or type(max_tasks) is int and max_tasks > 0, 'invalid_max_tasks')
    require(snapshot.get('force_finish') is force_finish, 'dry_run_options_changed')
    require(snapshot['apply_allowed'], 'dry_run_gate_failed')
    require(isinstance(expected_digest, str) and re.fullmatch(r'[a-f0-9]{64}', expected_digest)
            and hmac.compare_digest(snapshot['digest'], expected_digest)
            and hmac.compare_digest(plan_digest(snapshot['orders'], force_finish), expected_digest), 'dry_run_digest_changed')
    orders = snapshot['orders']
    scope = {group['work_order_code']: group for group in load_scope()}
    require(len(orders) == len(scope) and {group['work_order_code'] for group in orders} == set(scope),
            'order_outside_scope')
    for group in orders:
        _scope_identity(group, scope[group['work_order_code']])
        require(all(row['reported_quantity'] is not None and row['action'] == action_for_status(row['status'])
                    for row in group['tasks']), 'dry_run_gate_failed')
        require(group['status'] != 5 or all(row['status'] in (4, 5) for row in group['tasks']),
                'closed_order_has_open_tasks')
    task_results, stop_reason, selected, total_targets = finalize_tasks(
        send, orders, emit, expected_digest, force_finish=force_finish, max_tasks=max_tasks,
        preflight=_fixed_task_preflight,
    )
    # A task-stage stop does not strand work orders whose tasks are already final.
    # A bounded trial must not close another, unselected work order either.
    allowed_codes = None if max_tasks is None else {group['work_order_code'] for group, _ in selected}
    results = _close_groups(send, orders, emit, expected_digest, allowed_codes=allowed_codes)
    attempted_orders = {row['work_order_code'] for row in results}
    results.extend({'work_order_code': group['work_order_code'],
                    **({'outcome': 'not_attempted', 'reason': 'max_tasks'}
                       if allowed_codes is not None and group['work_order_code'] not in allowed_codes
                       else {'outcome': 'not_sent'})}
                   for group in orders if group['work_order_code'] not in attempted_orders)
    return {'mode': 'apply', 'digest': expected_digest, 'force_finish': force_finish,
            'max_tasks': max_tasks, 'selected_task_count': len(selected), 'limit_reached': len(selected) < total_targets,
            'results': results,
            'counts': dict(Counter(row['outcome'] for row in results)),
            'task_results': task_results, 'task_counts': dict(Counter(row['outcome'] for row in task_results)),
            **_plan_counts(orders),
            'action_outcomes': {action: dict(Counter(row['outcome'] for row in task_results if row['action'] == action))
                                for action in ('cancel', 'finish', 'resume_finish', 'none')},
            'state_outcomes': {str(state): dict(Counter(row['outcome'] for row in task_results
                                                       if row['status_before'] == state))
                               for state in range(1, 6)},
            'rejection_reasons': [dict(zip(('reason', 'mes_code', 'mes_sub_code', 'mes_message'), key), count=count)
                                  for key, count in Counter(tuple(row.get(key) for key in
                                      ('reason', 'mes_code', 'mes_sub_code', 'mes_message'))
                                      for row in task_results if row['outcome'] == 'rejected').most_common()],
            'stop_reason': stop_reason, 'cancellation_irreversible': True,
            'cancellation_notice': '已取消的生产任务不可恢复 / 취소한 任务는 되돌릴 수 없습니다.',
            'reverse_close_path': REVERSE_CLOSE,
            'reverse_candidates': [{key: row[key] for key in ('work_order_id', 'work_order_code', 'status_before')}
                                   for row in results if row['outcome'] == 'confirmed']}


class _RequestFailure(Exception):
    def __init__(self, kind, *, retryable=False):
        self.kind = kind
        self.retryable = retryable


def mes_sender(path, body):
    """Bounded retries for reads only; every lifecycle write is single-shot."""
    require(path in READ_PHASES or path in WRITE_PHASES, 'route_not_allowed')
    import requests
    from inventory.mes import MES_BASE_URL, MES_ROUTE_BASE, get_app_access_token
    from .mes_execution_contract import MesExecutionContractError, parse_json_exact

    phase = READ_PHASES.get(path) or WRITE_PHASES[path]
    attempts = len(READ_RETRY_DELAYS) + 1 if path in READ_PHASES else 1
    for attempt in range(attempts):
        # Serial command: spacing before every attempt also separates read/write
        # boundaries. Keep the shared reader/parser and other MES callers unchanged.
        sleep(MES_CALL_INTERVAL_SECONDS)
        try:
            response = requests.post(
                MES_BASE_URL + MES_ROUTE_BASE + path,
                params={'access_token': get_app_access_token()}, json=body,
                timeout=MES_READ_TIMEOUT if path in READ_PHASES else MES_CLOSE_TIMEOUT,
                allow_redirects=False,
            )
            http_status = response.status_code
            if type(http_status) is not int or not 100 <= http_status <= 599:
                raise _RequestFailure('http_invalid')
            if http_status != 200:
                raise _RequestFailure(f'http_{http_status}',
                                      retryable=http_status == 429 or http_status >= 500)
            if response.history:
                raise _RequestFailure('redirect')
            try:
                payload = parse_json_exact(response.content)
            except (MesExecutionContractError, ValueError, TypeError):
                raise _RequestFailure('json_parse', retryable=True) from None
            code = payload.get('code') if isinstance(payload, dict) else None
            if path in WRITE_PHASES and type(code) is int and code != 200:
                kind = 'no_permission' if code == 3500060 else f'code_{code}'
                raise CleanupRejected(f'mes_result_unavailable:{phase}:{kind}', _rejection_fields(payload))
            if type(code) is int and code == 3500060:
                raise _RequestFailure('no_permission')
            if type(code) is not int or code != 200:
                kind = f'code_{code}' if type(code) is int and -999999 <= code <= 999999 else 'code_invalid'
                raise _RequestFailure(kind, retryable=True)
            return payload
        except CleanupRejected:
            raise
        except requests.ConnectTimeout:
            failure = _RequestFailure('connect_timeout', retryable=True)
        except (requests.Timeout, TimeoutError):
            failure = _RequestFailure('timeout', retryable=True)
        except (requests.ConnectionError, ConnectionError):
            failure = _RequestFailure('connection', retryable=True)
        except _RequestFailure as error:
            failure = error
        except Exception:
            failure = _RequestFailure('unexpected')
        if not failure.retryable or attempt + 1 == attempts:
            error_type = CleanupConnectTimeout if failure.kind == 'connect_timeout' else CleanupBlocked
            raise error_type(f'mes_result_unavailable:{phase}:{failure.kind}') from None
        sleep(READ_RETRY_DELAYS[attempt])
