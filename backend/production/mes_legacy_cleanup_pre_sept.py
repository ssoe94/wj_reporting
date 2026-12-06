"""Operator-invoked cleanup for open orders created before September 2026."""

import hmac
import json
import re
import sys
from collections import Counter
from datetime import datetime
from time import monotonic

from . import mes_legacy_cleanup as legacy

BASE_LIST = legacy.BASE_LIST
MIN_ORDERS, MAX_ORDERS = 600, 700
PAGE_SIZE = 20
MAX_LIST_PAGES = 100
PROGRESS_INTERVAL = 50
RECENT_DATE = '2026-11-06'


def _midnight_ms(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=legacy.SHANGHAI).timestamp() * 1000)


def _order_list(send):
    orders = []
    codes, ids = set(), set()
    total = None
    started = monotonic()
    for page in range(1, MAX_LIST_PAGES + 1):
        legacy.require(monotonic() - started < legacy.TASK_LIST_TIME_BUDGET_SECONDS, 'mes_time_limit')
        data = legacy.envelope(send(BASE_LIST, {
            'workOrderStatusList': [0, 1, 2, 3, 4], 'createdAtTo': _midnight_ms(legacy.CUTOFF),
            'page': page, 'size': PAGE_SIZE,
        }))
        legacy.require(isinstance(data, dict) and isinstance(data.get('list'), list)
                       and type(data.get('total')) is int and data['total'] >= 0, 'invalid_order_page')
        if total is None:
            total = data['total']
        legacy.require(total == data['total'] and len(data['list']) == min(PAGE_SIZE, total - len(orders)),
                       'order_list_count_mismatch')
        for row in data['list']:
            legacy.require(isinstance(row, dict), 'invalid_order_page')
            code, order_id = legacy.text(row.get('workOrderCode')), legacy.identifier(row.get('workOrderId'))
            legacy.require(code not in codes and order_id not in ids, 'duplicate_order_identity')
            codes.add(code)
            ids.add(order_id)
            orders.append({
                'work_order_code': code, 'work_order_id': order_id,
                'status': legacy.status(row.get('workOrderStatus')),
                'created_at': legacy.date_text(row.get('createdAt')),
                'planned_start': legacy.date_text(row.get('plannedStartTime')),
                'updated_at': legacy.date_text(row.get('updatedAt')),
            })
        if len(orders) == total:
            return sorted(orders, key=lambda order: order['work_order_code'])
    raise legacy.CleanupBlocked('order_list_page_limit')


def _fixed_scope_keys():
    fixture = legacy.load_scope()
    return ({order['work_order_code'] for order in fixture}, {order['work_order_id'] for order in fixture})


def _exclusion(order, fixture, include_recent):
    if order['work_order_code'].upper().startswith('WJ-'):
        return 'wj_order'
    if order['work_order_code'] in fixture[0] or order['work_order_id'] in fixture[1]:
        return 'fixed_fixture'
    if order['created_at'] is None:
        return 'missing_created_at'
    if order['created_at'][:10] >= legacy.CUTOFF:
        return 'created_after_cutoff'
    if order['status'] == 5:
        return 'already_closed'
    if order['updated_at'] is None:
        return 'missing_updated_at'
    if not include_recent and order['updated_at'][:10] >= RECENT_DATE:
        return 'recent_activity'
    return None


def _read_order_tasks(send, order):
    tasks = legacy.read_tasks(send, order_id=order['work_order_id'])
    legacy.require(all(row['work_order_code'] == order['work_order_code'] for row in tasks),
                   'order_tasks_mismatch')
    return tasks


def _plan_digest(orders, force_finish, include_recent):
    return legacy.digest({'scope': 'pre_sept', 'orders': orders, 'force_finish': force_finish,
                          'include_recent': include_recent})


def _progress(event, processed, total, started):
    if processed % PROGRESS_INTERVAL == 0 or processed == total:
        print(json.dumps({'event': event, 'processed': processed, 'total': total,
                          'elapsed_seconds': round(monotonic() - started, 1)}), file=sys.stderr, flush=True)


def discover(send, *, force_finish=False, include_recent=False):
    legacy.require(type(force_finish) is bool and type(include_recent) is bool, 'invalid_cleanup_options')
    fixture = _fixed_scope_keys()
    orders, excluded, blockers = [], [], []
    started = monotonic()
    try:
        listed = _order_list(send)
    except Exception as error:
        listed = []
        blockers.append({'reason': legacy._diagnostic(error, 'order_list_unavailable')})
    candidates = []
    for order in listed:
        reason = _exclusion(order, fixture, include_recent)
        if reason:
            excluded.append({**order, 'reason': reason})
        else:
            candidates.append(order)
    within_gate = MIN_ORDERS <= len(candidates) <= MAX_ORDERS
    if not within_gate:
        blockers.append({'reason': 'order_count_outside_gate', 'count': len(candidates)})
    seen_tasks = set()
    # If the upper bound fails, do not fan out unexpectedly large task reads.
    for processed, order in enumerate(candidates if len(candidates) <= MAX_ORDERS else (), 1):
        try:
            tasks = _read_order_tasks(send, order)
            for row in tasks:
                legacy.require(row['task_id'] not in seen_tasks, 'duplicate_task_identity')
                seen_tasks.add(row['task_id'])
                if row['action'] != 'none':
                    legacy.require(row['reported_quantity'] is not None, 'reported_quantity_unknown')
                    row['status'] = legacy.read_task_state(send, row, order['work_order_id'])['status']
                    row['action'] = legacy.action_for_status(row['status'])
            orders.append({**order, 'tasks': tasks, 'close_eligible': _all_final(tasks)})
        except Exception as error:
            blockers.append({'work_order_code': order['work_order_code'],
                             'reason': legacy._diagnostic(error, 'order_tasks_unavailable')})
        _progress('discovery_progress', processed, len(candidates), started)
    return {
        'mode': 'dry_run', 'cutoff': legacy.CUTOFF, 'recent_since': RECENT_DATE,
        'listed_count': len(listed), 'candidate_count': len(candidates), 'order_count': len(orders),
        'task_count': sum(len(order['tasks']) for order in orders),
        'close_eligible_count': sum(order['close_eligible'] for order in orders),
        'order_state_counts': dict(Counter(str(order['status']) for order in orders)),
        'process_counts': dict(Counter(row['process_code'] for order in orders for row in order['tasks'])),
        **legacy._plan_counts(orders), 'orders': orders, 'excluded': excluded, 'blockers': blockers,
        'force_finish': force_finish, 'include_recent': include_recent, 'apply_allowed': not blockers,
        'digest': _plan_digest(orders, force_finish, include_recent),
    }


def _all_final(tasks):
    return all(row['status'] in (4, 5) for row in tasks)


def _fresh_order(send, expected):
    fresh = legacy.read_order(send, expected['work_order_code'], with_updated_at=True)
    legacy.require(all(fresh[key] == expected[key] for key in
                       ('work_order_id', 'work_order_code', 'created_at', 'planned_start')),
                   'preflight_changed')
    return fresh


def _task_preflight(send, expected):
    order = _fresh_order(send, expected)
    fresh = {**order, 'tasks': _read_order_tasks(send, order)}
    legacy._same_manifest_group(fresh, expected)


def _close_preflight(send, expected, *, touched):
    fresh = _fresh_order(send, expected)
    if fresh['status'] == 5:
        return fresh, 'already_closed'
    legacy.require(fresh['updated_at'] is not None, 'missing_updated_at')
    if not touched:
        legacy.require(fresh['updated_at'] == expected['updated_at'] and fresh['status'] == expected['status'],
                       'preflight_changed')
    if expected['close_eligible']:
        # Discovery already read this list. Allow the close only if the direct
        # order still matches it, and let MES enforce the final-task constraint.
        return fresh, None
    tasks = _read_order_tasks(send, fresh)
    wanted = {row['task_id']: row for row in expected['tasks']}
    legacy.require(len(tasks) == len(wanted) and {row['task_id'] for row in tasks} == set(wanted),
                   'preflight_changed')
    for row in tasks:
        previous = wanted[row['task_id']]
        legacy.require(all(row[key] == previous[key] for key in legacy.TASK_IDENTITY_FIELDS),
                       'task_scope_identity_changed')
        if row['action'] != 'none':
            row['status'] = legacy.read_task_state(send, row, fresh['work_order_id'])['status']
    return fresh, None if _all_final(tasks) else 'skipped_tasks_not_final'


def _close_batch(send, orders, emit, expected_digest):
    codes = [order['work_order_code'] for order in orders]
    emit({'event': 'batch_sending', 'work_order_codes': codes, 'digest': expected_digest})
    failed, ack_error, rejection = {}, None, None
    try:
        ack = send(legacy.CLOSE, {'workOrderCodeList': codes, 'operateReason': legacy.REASON})
        failed = legacy.failed_reasons(ack, codes)
    except legacy.CleanupConnectTimeout as error:
        return [{'work_order_code': code, 'outcome': 'not_sent', 'reason': str(error)} for code in codes]
    except Exception as error:
        ack_error = legacy._diagnostic(error, 'close_result_unavailable')
        if isinstance(error, legacy.CleanupRejected):
            if error.fields.get('mes_need_check') == 1:
                rejection = 'mes_confirmation_required'
            elif error.fields.get('mes_code') == 3500060:
                rejection = 'no_permission'
        if ack_error in ('no_permission', 'mes_confirmation_required'):
            rejection = ack_error
    results = []
    for before in orders:
        code = before['work_order_code']
        result = {'work_order_code': code, 'work_order_id': before['work_order_id'],
                  'status_before': before['status']}
        if code in failed:
            result['failed_reason'] = failed[code]
        try:
            after = _fresh_order(send, before)
            result['readback'] = after
            if rejection:
                result.update(outcome='rejected', reason=rejection)
            elif after['status'] == 5:
                result['outcome'] = 'confirmed'
            elif code in failed:
                result['outcome'] = 'rejected'
            else:
                result.update(outcome='uncertain', reason=ack_error or 'order_close_unverified')
        except Exception as error:
            result.update(outcome='rejected' if rejection else 'uncertain',
                          reason=rejection or legacy._diagnostic(error, 'readback_unavailable'))
        results.append(result)
    return results


def _close_orders(send, orders, emit, expected_digest, *, touched, max_close):
    results = []
    started, attempted = monotonic(), 0
    stop_reason, last_rejection, repeat = None, None, 0
    for offset in range(0, len(orders), legacy.BATCH_SIZE):
        eligible = []
        for order in orders[offset:offset + legacy.BATCH_SIZE]:
            code = order['work_order_code']
            try:
                if max_close is not None and attempted + len(eligible) >= max_close:
                    result = {'work_order_code': code, 'outcome': 'not_attempted', 'reason': 'max_close'}
                elif stop_reason:
                    result = {'work_order_code': code, 'outcome': 'not_sent', 'reason': stop_reason}
                else:
                    fresh, outcome = _close_preflight(send, order, touched=code in touched)
                    if outcome is None:
                        eligible.append(fresh)
                        continue
                    result = {'work_order_code': code, 'outcome': outcome}
            except Exception as error:
                result = {'work_order_code': code, 'outcome': 'blocked',
                          'reason': legacy._diagnostic(error, 'preflight_changed_or_unavailable')}
            results.append(result)
            emit({'event': 'order_result', **result})
        if eligible:
            batch = _close_batch(send, eligible, emit, expected_digest)
            attempted += len(eligible)
            for result in batch:
                results.append(result)
                emit({'event': 'order_result', **result})
                if result['outcome'] in ('uncertain', 'not_sent'):
                    stop_reason = result['reason']
                if result['outcome'] == 'rejected':
                    reason = result.get('failed_reason') or result.get('reason') or 'mes_rejected'
                    repeat = repeat + 1 if reason == last_rejection else 1
                    last_rejection = reason
                    if repeat >= 10:
                        stop_reason = stop_reason or 'consecutive_close_rejections'
                else:
                    last_rejection, repeat = None, 0
        # Report progress in fixed increments even though writes use batches of 30.
        end = min(offset + legacy.BATCH_SIZE, len(orders))
        for count in range((offset // PROGRESS_INTERVAL + 1) * PROGRESS_INTERVAL, end + 1, PROGRESS_INTERVAL):
            _progress('close_progress', count, len(orders), started)
        if end == len(orders) and end % PROGRESS_INTERVAL:
            _progress('close_progress', end, len(orders), started)
    return results, stop_reason


def apply_cleanup(send, snapshot, expected_digest, emit, *, force_finish=False, include_recent=False,
                  max_tasks=None, max_close=None):
    legacy.require(type(force_finish) is bool and type(include_recent) is bool, 'invalid_cleanup_options')
    for name, limit in (('max_tasks', max_tasks), ('max_close', max_close)):
        legacy.require(limit is None or type(limit) is int and limit > 0, f'invalid_{name}')
    legacy.require(snapshot.get('force_finish') is force_finish
                   and snapshot.get('include_recent') is include_recent, 'dry_run_options_changed')
    orders = snapshot['orders']
    legacy.require(snapshot['apply_allowed'] and not snapshot['blockers']
                   and MIN_ORDERS <= len(orders) <= MAX_ORDERS, 'dry_run_gate_failed')
    legacy.require(isinstance(expected_digest, str) and re.fullmatch(r'[a-f0-9]{64}', expected_digest)
                   and hmac.compare_digest(snapshot['digest'], expected_digest)
                   and hmac.compare_digest(_plan_digest(orders, force_finish, include_recent), expected_digest),
                   'dry_run_digest_changed')
    fixture = _fixed_scope_keys()
    legacy.require(all(_exclusion(order, fixture, include_recent) is None for order in orders),
                   'order_outside_scope')
    task_results, stop_reason, selected, total = legacy.finalize_tasks(
        send, orders, emit, expected_digest, force_finish=force_finish, max_tasks=max_tasks,
        preflight=_task_preflight, batch_size=PROGRESS_INTERVAL,
    )
    touched = {row['work_order_code'] for row in task_results if row['outcome'] == 'confirmed'}
    results, close_stop = _close_orders(send, orders, emit, expected_digest, touched=touched, max_close=max_close)
    processes = {row['task_id']: row['process_code'] for order in orders for row in order['tasks']}
    process_outcomes = {process: Counter() for process in sorted(set(processes.values()))}
    for row in task_results:
        process_outcomes[processes[row['task_id']]][row['outcome']] += 1
    rejection_keys = ('reason', 'mes_code', 'mes_sub_code', 'mes_message')
    task_rejections = Counter(tuple(row.get(key) for key in rejection_keys)
                              for row in task_results if row['outcome'] == 'rejected')
    close_failures = Counter(row.get('failed_reason') or row.get('reason') or 'mes_rejected'
                             for row in results if row['outcome'] == 'rejected')
    return {
        'mode': 'apply', 'digest': expected_digest, 'force_finish': force_finish,
        'include_recent': include_recent, 'max_tasks': max_tasks, 'max_close': max_close,
        'selected_task_count': len(selected), 'limit_reached': len(selected) < total,
        'task_results': task_results, 'task_counts': dict(Counter(row['outcome'] for row in task_results)),
        'results': results, 'counts': dict(Counter(row['outcome'] for row in results)),
        **legacy._plan_counts(orders), 'process_counts': dict(Counter(processes.values())),
        'process_outcomes': process_outcomes,
        'action_outcomes': {action: dict(Counter(row['outcome'] for row in task_results if row['action'] == action))
                            for action in ('cancel', 'finish', 'resume_finish', 'none')},
        'state_outcomes': {str(state): dict(Counter(row['outcome'] for row in task_results
                                                   if row['status_before'] == state)) for state in range(1, 6)},
        'rejection_reasons': [dict(zip(rejection_keys, key), count=count)
                              for key, count in task_rejections.most_common(10)],
        'close_failure_reasons': [{'reason': reason, 'count': count}
                                  for reason, count in close_failures.most_common(10)],
        'stop_reason': stop_reason, 'close_stop_reason': close_stop,
        'cancellation_irreversible': True,
        'cancellation_notice': '已取消的生产任务不可恢复 / 취소한 任务는 되돌릴 수 없습니다.',
        'reverse_close_path': legacy.REVERSE_CLOSE,
        'reverse_candidates': [{key: row[key] for key in ('work_order_id', 'work_order_code', 'status_before')}
                               for row in results if row['outcome'] == 'confirmed'],
    }
