"""One-time, operator-invoked legacy ZS cleanup. No cron, web route or DB writes.

The 2026-12-06 authorization is deliberately fixed: 150–180 open ZS tasks,
non-WJ work orders dated before September. A reviewed dry-run digest fences
apply. Each batch is read again before sending once and verified afterwards.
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
from time import monotonic, sleep
from zoneinfo import ZoneInfo

from .mes_task_reader import read_task_pages

TASK_LIST = '/mfg/open/v1/produce_task/_list'
TASK_DETAIL = '/mfg/open/v2/produce_task/_detail'
BASE_DETAIL = '/med/open/v2/work_order/base/_detail'
CLOSE = '/med/open/v2/work_order/batch_close'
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
READ_PHASES = {TASK_LIST: 'task_list', TASK_DETAIL: 'task_detail', BASE_DETAIL: 'base_detail'}
FAILURE_REASON_MAX_LENGTH = 200


class CleanupBlocked(ValueError):
    """Fixed diagnostic codes only; never expose a provider exception or token."""


class CleanupConnectTimeout(CleanupBlocked):
    """No connection was established; distinct from an uncertain read timeout."""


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


def read_order(send, code):
    data = envelope(send(BASE_DETAIL, {'workOrderCode': code, 'warehouseFlag': False}))
    require(isinstance(data, dict) and data.get('code') == code, 'order_identity_changed')
    return {
        'work_order_id': identifier(data.get('id')), 'work_order_code': code,
        'status': status(data.get('status')), 'created_at': date_text(data.get('createdAt')),
        'planned_start': date_text(data.get('plannedStartTime')),
    }


def old_order(order):
    dates = [order[key] for key in ('created_at', 'planned_start') if order[key] is not None]
    require(bool(dates), 'missing_order_date')
    # Both known dates must be old: an old planned start cannot hide a new order.
    return all(value[:10] < CUTOFF for value in dates)


def read_group(send, code):
    order = read_order(send, code)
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
    if isinstance(material, dict) and material.get('code') is not None:
        require(material['code'] == expected['part_no'], 'task_part_changed')
    if row.get('processCode') is not None:
        require(row['processCode'] == expected['process_code'], 'task_process_changed')
    return {'task_id': expected['task_id'], 'task_code': expected['task_code'],
            'work_order_id': order_id, 'work_order_code': expected['work_order_code'], 'status': current}


def active_states(send, group):
    return [read_task_state(send, row, group['work_order_id']) for row in group['tasks']
            if row['status'] in (1, 2, 3)]


def digest(orders):
    encoded = json.dumps(orders, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


def discover(send):
    started = monotonic()
    opened = read_tasks(send)
    require(all(row['status'] in (1, 2, 3) for row in opened), 'open_list_status_mismatch')
    candidates = [row for row in opened if row['process_code'] == 'ZS'
                  and not row['work_order_code'].startswith('WJ-')]
    require(len({row['work_order_code'] for row in candidates}) <= 500, 'order_read_limit')
    orders, excluded, blockers = [], [], []
    codes = sorted({row['work_order_code'] for row in candidates})
    for processed, code in enumerate(codes, 1):
        group = read_group(send, code)
        active = [row for row in group['tasks'] if row['status'] in (1, 2, 3)]
        expected = [row for row in opened if row['work_order_code'] == code]
        require(active == expected, 'task_snapshot_changed')
        if not old_order(group):
            excluded.append({**group, 'reason': 'not_before_cutoff'})
        elif any(row['process_code'] != 'ZS' for row in active):
            blockers.append({'work_order_code': code, 'reason': 'other_open_process'})
        elif group['status'] not in (1, 2, 3, 4):
            blockers.append({'work_order_code': code, 'reason': 'order_not_open'})
        else:
            orders.append(group)
        if processed % 20 == 0:
            print(json.dumps({'event': 'discovery_progress', 'processed': processed,
                              'total': len(codes), 'elapsed_seconds': round(monotonic() - started, 1)}),
                  file=sys.stderr, flush=True)
    count = sum(row['status'] in (1, 2, 3) for group in orders for row in group['tasks'])
    if not 150 <= count <= 180:
        blockers.append({'reason': 'task_count_outside_150_180'})
    return {'mode': 'dry_run', 'cutoff': CUTOFF, 'reason': REASON,
            'task_count': count, 'order_count': len(orders), 'orders': orders,
            'excluded': excluded, 'blockers': blockers, 'apply_allowed': not blockers,
            'digest': digest(orders), 'reverse_close_path': REVERSE_CLOSE}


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


def apply_cleanup(send, snapshot, expected_digest, emit):
    require(snapshot['apply_allowed'], 'dry_run_gate_failed')
    require(isinstance(expected_digest, str) and re.fullmatch(r'[a-f0-9]{64}', expected_digest)
            and hmac.compare_digest(snapshot['digest'], expected_digest), 'dry_run_digest_changed')
    results = []
    orders = snapshot['orders']
    for offset in range(0, len(orders), BATCH_SIZE):
        batch = orders[offset:offset + BATCH_SIZE]
        before_states = {}
        try:
            fresh = [read_group(send, group['work_order_code']) for group in batch]
            require(fresh == batch, 'preflight_changed')
            for group in batch:
                states = active_states(send, group)
                before_states[group['work_order_code']] = states
                expected = {row['task_id']: row['status'] for row in group['tasks']}
                require(all(row['status'] == expected[row['task_id']] for row in states), 'preflight_changed')
        except Exception as error:
            results.extend({'work_order_code': group['work_order_code'], 'outcome': 'blocked',
                            'reason': str(error) if isinstance(error, CleanupBlocked)
                            else 'preflight_changed_or_unavailable'} for group in batch)
            break
        codes = [group['work_order_code'] for group in batch]
        # Emit exact targets BEFORE the one-shot write, including when the job dies.
        emit({'event': 'batch_sending', 'work_order_codes': codes, 'digest': expected_digest})
        failed, ack_valid, ack_error = {}, True, None
        try:
            payload = send(CLOSE, {'workOrderCodeList': codes, 'operateReason': REASON})
            failed = failed_reasons(payload, codes)
        except CleanupConnectTimeout as error:
            # Requests' ConnectTimeout means the connection was not established.
            # Do not retry CLOSE, read back, or proceed to another batch.
            for group in batch:
                result = {'work_order_code': group['work_order_code'], 'outcome': 'not_sent',
                          'reason': str(error)}
                results.append(result)
                emit({'event': 'order_result', **result})
            break
        except Exception as error:
            ack_valid = False
            ack_error = str(error) if isinstance(error, CleanupBlocked) else 'close_result_unavailable'
        uncertain = False
        for before in batch:
            code = before['work_order_code']
            after = None
            unchanged = False
            readback_error = None
            try:
                after = read_order(send, code)
                identity = after['work_order_id'] == before['work_order_id']
                states = active_states(send, before)
                unchanged = after == {key: value for key, value in before.items() if key != 'tasks'} \
                    and states == before_states[code]
                after['task_states'] = states
                closed = identity and after['status'] == 5 and all(row['status'] == 5 for row in states)
            except Exception as error:
                closed = False
                readback_error = str(error) if isinstance(error, CleanupBlocked) else 'readback_unavailable'
            if closed and ack_valid and code not in failed:
                outcome = 'confirmed'
            elif ack_valid and code in failed and unchanged:
                outcome = 'rejected'
            else:
                outcome = 'uncertain'
                uncertain = True
            result = {'work_order_code': code, 'work_order_id': before['work_order_id'],
                      'status_before': before['status'], 'outcome': outcome, 'readback': after}
            if code in failed:
                result['failed_reason'] = failed[code]
            if readback_error or ack_error:
                result['reason'] = readback_error or ack_error
            results.append(result)
            emit({'event': 'order_result', **result})
        if uncertain:
            break  # No retry, and do not send another batch after an uncertain result.
    attempted = {row['work_order_code'] for row in results}
    results.extend({'work_order_code': group['work_order_code'], 'outcome': 'not_sent'}
                   for group in orders if group['work_order_code'] not in attempted)
    return {'mode': 'apply', 'digest': expected_digest, 'results': results,
            'counts': dict(Counter(row['outcome'] for row in results)),
            'reverse_close_path': REVERSE_CLOSE,
            'reverse_candidates': [{'work_order_id': row['work_order_id'],
                                   'work_order_code': row['work_order_code'],
                                   'status_before': row['status_before']} for row in results
                                  if row['outcome'] in ('confirmed', 'uncertain')]}


class _RequestFailure(Exception):
    def __init__(self, kind, *, retryable=False):
        self.kind = kind
        self.retryable = retryable


def mes_sender(path, body):
    """Bounded retries for reads only; CLOSE is always a single attempt."""
    require(path in (TASK_LIST, TASK_DETAIL, BASE_DETAIL, CLOSE), 'route_not_allowed')
    import requests
    from inventory.mes import MES_BASE_URL, MES_ROUTE_BASE, get_app_access_token
    from .mes_execution_contract import MesExecutionContractError, parse_json_exact

    phase = READ_PHASES.get(path, 'close')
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
            if type(code) is int and code == 3500060:
                raise _RequestFailure('no_permission')
            if type(code) is not int or code != 200:
                kind = f'code_{code}' if type(code) is int and -999999 <= code <= 999999 else 'code_invalid'
                raise _RequestFailure(kind, retryable=True)
            return payload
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
