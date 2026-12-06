"""Synthetic-only cleanup contracts: no settings, database or MES connection."""
import copy
import io
import json
import sys
import unittest
from contextlib import contextmanager
from datetime import datetime
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call, patch

import requests

from django.core.management.base import CommandError

from . import mes_legacy_cleanup as cleanup
from .management.commands.cleanup_legacy_injection_tasks import Command


def epoch(day):
    return int(datetime.fromisoformat(day + 'T00:00:00+08:00').timestamp() * 1000)


class SyntheticMes:
    def __init__(self, count=164, tasks_per_order=2):
        self.orders, self.tasks, self.calls = {}, [], []
        self.fail = set()
        self.write_exception = None
        self.ack_override = None
        self.after_write = None
        self.closed_task_status = None
        self.task_write_exception = None
        self.task_ack_override = None
        self.task_rejections = {}
        self.task_after_write = None
        self.task_final_states = {}
        self.close_states = []
        self.lag_task_list = False
        self.list_snapshot = None
        self.task_detail_status = {}
        for number in range(1, count + 1):
            group = (number - 1) // tasks_per_order + 1
            code = f'GD-{group:04}'
            self.orders[code] = {
                'id': group, 'code': code, 'status': {'code': 3},
                'createdAt': epoch('2026-08-01'), 'plannedStartTime': epoch('2026-08-02'),
            }
            self.tasks.append({
                'taskId': number, 'taskCode': f'{code}-RW-{number}', 'workOrderCode': code,
                'processCode': 'ZS', 'taskStatus': {'code': 2},
                'progressReportOpenVO': {
                    'materialInfo': {'baseInfo': {'code': f'PART-{number % 11}'}},
                    'alreadyReportedAmount': {'amount': '12.340', 'unit': {'id': 1}},
                },
            })

    def __call__(self, path, body):
        self.calls.append((path, copy.deepcopy(body)))
        if path == cleanup.TASK_LIST:
            rows = self.list_snapshot if self.list_snapshot is not None else self.tasks
            if 'workOrderIdList' in body:
                codes = {key for key, value in self.orders.items() if value['id'] in body['workOrderIdList']}
                rows = [row for row in rows if row['workOrderCode'] in codes]
            if 'taskStatusList' in body:
                rows = [row for row in rows if row['taskStatus']['code'] in body['taskStatusList']]
            start = (body['page'] - 1) * body['size']
            return {'code': 200, 'data': {'list': copy.deepcopy(rows[start:start + body['size']]), 'total': len(rows)}}
        if path == cleanup.BASE_DETAIL:
            return {'code': 200, 'data': copy.deepcopy(self.orders[body['workOrderCode']])}
        if path == '/mfg/open/v2/produce_task/_detail':
            row = next(row for row in self.tasks if row['taskId'] == body['taskId'])
            return {'code': 200, 'data': {
                'taskId': row['taskId'], 'taskCode': row['taskCode'],
                'relatedWorkOrderId': self.orders[row['workOrderCode']]['id'],
                'relatedWorkOrderCode': row['workOrderCode'], 'relatedProcessCode': row['processCode'],
                'taskStatus': {'code': self.task_detail_status.get(row['taskId'], row['taskStatus']['code'])},
                'workOrderMainOutputMaterial': {'code': row['progressReportOpenVO']['materialInfo']['baseInfo']['code']},
            }}
        if path in (cleanup.FINISH, cleanup.CANCEL, cleanup.RESUME):
            if self.task_write_exception:
                raise self.task_write_exception
            row = next(row for row in self.tasks if row['taskId'] == body['taskId'])
            response = self.task_rejections.get((row['taskId'], path), self.task_rejections.get(row['taskId'], self.task_ack_override))
            if response is None:
                required = {cleanup.CANCEL: 1, cleanup.FINISH: 2, cleanup.RESUME: 3}[path]
                response = {'code': 200, 'data': {}} if row['taskStatus']['code'] == required else {
                    'code': 400, 'subCode': 'INVALID_TASK_STATE', 'message': '任务状态无法更新'}
            if response.get('code') == 200 and response.get('needCheck') in (None, 0):
                if self.lag_task_list and self.list_snapshot is None:
                    self.list_snapshot = copy.deepcopy(self.tasks)
                desired = {cleanup.FINISH: 4, cleanup.CANCEL: 5, cleanup.RESUME: 2}[path]
                row['taskStatus']['code'] = self.task_final_states.get((row['taskId'], path),
                    self.task_final_states.get(row['taskId'], desired))
            if self.task_after_write:
                self.task_after_write(self, row)
            return copy.deepcopy(response)
        if path == cleanup.CLOSE:
            if self.write_exception:
                raise self.write_exception
            codes = body['workOrderCodeList']
            self.close_states.append({code: [row['taskStatus']['code'] for row in self.tasks
                                            if row['workOrderCode'] == code] for code in codes})
            if self.lag_task_list and self.list_snapshot is None:
                self.list_snapshot = copy.deepcopy(self.tasks)
            for code in codes:
                if code not in self.fail:
                    self.orders[code]['status']['code'] = 5
                    for row in self.tasks:
                        if row['workOrderCode'] == code and self.closed_task_status is not None:
                            row['taskStatus']['code'] = self.closed_task_status
            if self.after_write:
                self.after_write(self, codes)
            if self.ack_override is not None:
                return copy.deepcopy(self.ack_override)
            failed = sorted(set(codes) & self.fail)
            return {'code': 200, 'data': {'failAmount': len(failed), 'failResults': [
                {'workOrderCode': code, 'failedReason': 'synthetic rejection'} for code in failed]}}
        raise AssertionError(f'Unexpected route: {path}')

    def writes(self):
        return [body for path, body in self.calls if path == cleanup.CLOSE]

    def task_writes(self):
        return [(path, body) for path, body in self.calls if path in (cleanup.FINISH, cleanup.CANCEL, cleanup.RESUME)]


class ScopeTestCase(unittest.TestCase):
    def mes_fixture(self, *args, **kwargs):
        """Freeze identities before a test mutates simulated MES state."""
        mes = SyntheticMes(*args, **kwargs)
        mes.scope = [{
            'work_order_id': str(order['id']), 'work_order_code': code,
            'status': order['status']['code'],
            'created_at': cleanup.date_text(order['createdAt']),
            'planned_start': cleanup.date_text(order['plannedStartTime']),
            'tasks': [cleanup.task(row) for row in mes.tasks if row['workOrderCode'] == code],
        } for code, order in sorted(mes.orders.items())]
        scope_patch = patch.object(cleanup, 'load_scope', side_effect=lambda: copy.deepcopy(mes.scope))
        scope_patch.start()
        self.addCleanup(scope_patch.stop)
        return mes


class DiscoveryTests(ScopeTestCase):
    def test_long_pages_fit_extended_budget_but_stop_at_600_seconds(self):
        for seconds_per_page, completes in ((100, True), (150, False)):
            with self.subTest(seconds_per_page=seconds_per_page):
                mes = self.mes_fixture(count=162, tasks_per_order=162)
                elapsed = [0]

                def slow_read(path, body):
                    elapsed[0] += seconds_per_page
                    return mes(path, body)

                with patch('production.mes_task_reader.monotonic', side_effect=lambda: elapsed[0]):
                    if completes:
                        self.assertEqual(len(cleanup.read_tasks(slow_read)), 162)
                    else:
                        with self.assertRaisesRegex(cleanup.CleanupBlocked, '^mes_time_limit$'):
                            cleanup.read_tasks(slow_read)
                self.assertEqual(len(mes.calls), 5 if completes else 4)
                self.assertFalse(mes.writes())

    def test_state_actions_are_included_in_reviewed_digest(self):
        snapshot = cleanup.discover(self.mes_fixture(5, 1))
        self.assertEqual(snapshot['digest'], cleanup.plan_digest(snapshot['orders']))
        changed = copy.deepcopy(snapshot['orders'])
        changed[0]['tasks'][0]['action'] = 'cancel'
        self.assertNotEqual(snapshot['digest'], cleanup.plan_digest(changed))

    def test_discovery_progress_goes_to_stderr_every_20_fixed_orders(self):
        mes = self.mes_fixture(82, 1)
        stderr, stdout = io.StringIO(), io.StringIO()
        with patch('sys.stderr', new=stderr), patch('sys.stdout', new=stdout), \
                patch.object(cleanup, 'monotonic', side_effect=[10, 11.25, 12.5, 13.75, 15]):
            result = cleanup.discover(mes)
        progress = [json.loads(line) for line in stderr.getvalue().splitlines()]
        self.assertEqual([row['processed'] for row in progress], [20, 40, 60, 80])
        self.assertEqual([row['total'] for row in progress], [82] * 4)
        self.assertEqual([row['elapsed_seconds'] for row in progress], [1.2, 2.5, 3.8, 5])
        self.assertTrue(all(row['event'] == 'discovery_progress' for row in progress))
        self.assertEqual(result['order_count'], 82)
        self.assertEqual(stdout.getvalue(), '')
        self.assertFalse(mes.writes())

    def test_large_task_rows_use_40_row_pages_within_exact_json_limit(self):
        from .mes_execution_contract import parse_json_exact, MesExecutionContractError
        mes = self.mes_fixture(count=162, tasks_per_order=162)
        for row in mes.tasks:
            row['synthetic_large_metadata'] = 'x' * 5300

        def bounded_send(path, body):
            return parse_json_exact(json.dumps(mes(path, body)).encode())

        oversized = json.dumps(mes(cleanup.TASK_LIST, {'page': 1, 'size': 100})).encode()
        self.assertGreater(len(oversized), 512 * 1024)
        with self.assertRaises(MesExecutionContractError):
            parse_json_exact(oversized)
        mes.calls.clear()
        for order_id in (None, '1'):
            rows = cleanup.read_tasks(bounded_send, order_id=order_id)
            self.assertEqual(len(rows), 162)
            self.assertEqual(len({row['task_id'] for row in rows}), 162)
        self.assertEqual(len(mes.calls), 10)
        self.assertTrue(all(body['size'] == 40 for _, body in mes.calls))
        self.assertFalse(mes.writes())

    def test_read_only_manifest_groups_tasks_and_preserves_exact_quantities(self):
        mes = self.mes_fixture()
        snapshot = cleanup.discover(mes)
        self.assertEqual((snapshot['task_count'], snapshot['order_count']), (164, 82))
        self.assertTrue(snapshot['apply_allowed'])
        self.assertEqual(mes.writes(), [])
        self.assertEqual(snapshot['orders'][0]['tasks'][0]['reported_quantity'], '12.340')
        self.assertEqual(snapshot['reverse_close_path'], cleanup.REVERSE_CLOSE)
        self.assertEqual(snapshot['digest'], cleanup.plan_digest(snapshot['orders']))

    def test_fixed_scope_reads_no_foreign_work_order_or_global_open_task_list(self):
        mes = self.mes_fixture(4, 1)
        mes.scope = mes.scope[:2]
        result = cleanup.discover(mes)
        self.assertEqual(result['order_count'], 2)
        self.assertTrue(result['apply_allowed'])
        queried = [body['workOrderCode'] for path, body in mes.calls if path == cleanup.BASE_DETAIL]
        self.assertEqual(queried, ['GD-0001', 'GD-0002'])
        self.assertTrue(all('workOrderIdList' in body for path, body in mes.calls if path == cleanup.TASK_LIST))

    def test_fixed_scope_is_valid_after_open_task_count_falls_below_previous_gate(self):
        mes = self.mes_fixture(162, 1)
        for row in mes.tasks[2:]:
            row['taskStatus']['code'] = 4
        result = cleanup.discover(mes)
        self.assertTrue(result['apply_allowed'])
        self.assertEqual(result['order_count'], 162)
        self.assertEqual(result['action_counts']['none'], 160)
        self.assertEqual(sum(value for key, value in result['action_counts'].items() if key != 'none'), 2)

    def test_cutoff_is_exclusive_and_fixture_order_new_date_blocks(self):
        for key in ('createdAt', 'plannedStartTime'):
            with self.subTest(key=key):
                mes = self.mes_fixture(2, 1)
                mes.orders['GD-0001'][key] = epoch('2026-09-01')
                self.assertFalse(cleanup.discover(mes)['apply_allowed'])
                self.assertFalse(mes.task_writes())
                self.assertFalse(mes.writes())

    def test_one_known_old_date_is_enough_but_two_missing_dates_block(self):
        for key in ('createdAt', 'plannedStartTime'):
            mes = self.mes_fixture(150)
            mes.orders['GD-0001'][key] = None
            self.assertTrue(cleanup.discover(mes)['apply_allowed'])
        mes.orders['GD-0001']['createdAt'] = None
        mes.orders['GD-0001']['plannedStartTime'] = None
        result = cleanup.discover(mes)
        self.assertFalse(result['apply_allowed'])
        self.assertEqual(result['blockers'][0]['reason'], 'missing_order_date')

    def test_invalid_dates_are_not_treated_as_missing_fallback(self):
        for value in (True, 0, -1, '2026-08-01', '1785513600000'):
            mes = self.mes_fixture()
            mes.orders['GD-0001']['createdAt'] = value
            with self.subTest(value=value):
                result = cleanup.discover(mes)
                self.assertFalse(result['apply_allowed'])
                self.assertEqual(result['blockers'][0]['reason'], 'invalid_order_date')

    def test_scope_process_or_part_change_blocks_whole_discovery(self):
        for change in ('process', 'part'):
            mes = self.mes_fixture(2)
            if change == 'process':
                mes.tasks[0]['processCode'] = 'JG'
            else:
                mes.tasks[0]['progressReportOpenVO']['materialInfo']['baseInfo']['code'] = 'OTHER'
            with self.subTest(change=change):
                self.assertFalse(cleanup.discover(mes)['apply_allowed'])
            self.assertFalse(mes.task_writes())

    def test_final_sibling_is_retained_as_none_action(self):
        mes = self.mes_fixture(2)
        mes.tasks[0]['taskStatus']['code'] = 5
        result = cleanup.discover(mes)
        self.assertTrue(result['apply_allowed'])
        self.assertEqual(len(result['orders'][0]['tasks']), 2)
        self.assertEqual(result['orders'][0]['tasks'][0]['action'], 'none')
        self.assertEqual(result['action_counts']['none'], 1)

    def test_draft_parent_blocks_but_closed_final_parent_is_a_valid_scope_entry(self):
        mes = self.mes_fixture(2)
        mes.orders['GD-0001']['status']['code'] = 0
        self.assertFalse(cleanup.discover(mes)['apply_allowed'])
        mes.orders['GD-0001']['status']['code'] = 5
        for row in mes.tasks:
            row['taskStatus']['code'] = 4
        result = cleanup.discover(mes)
        self.assertTrue(result['apply_allowed'])
        self.assertEqual(result['action_counts']['none'], 2)

    def test_direct_detail_state_overrides_lagging_search_list_during_discovery(self):
        mes = self.mes_fixture(2)
        mes.task_detail_status[1] = 4
        snapshot = cleanup.discover(mes)
        self.assertEqual(snapshot['orders'][0]['tasks'][0]['status'], 4)
        self.assertEqual(snapshot['orders'][0]['tasks'][0]['action'], 'none')
        self.assertFalse(mes.task_writes())

    def test_pagination_duplicate_partial_total_change_and_permission_failure_block(self):
        for failure in ('duplicate', 'partial', 'total_change', 'permission'):
            mes = self.mes_fixture(162, 162)

            def send(path, body):
                result = mes(path, body)
                if path == cleanup.TASK_LIST and 'workOrderIdList' in body:
                    if body['page'] == 1 and failure == 'partial':
                        result['data']['list'].pop()
                    if body['page'] == 2:
                        if failure == 'duplicate':
                            result['data']['list'][0] = copy.deepcopy(mes.tasks[0])
                        elif failure == 'total_change':
                            result['data']['total'] += 1
                        elif failure == 'permission':
                            result = {'code': 403, 'message': 'secret-synthetic-token'}
                return result

            with self.subTest(failure=failure):
                result = cleanup.discover(send)
                self.assertFalse(result['apply_allowed'])
            self.assertNotIn('secret-synthetic-token', json.dumps(result))
            self.assertEqual(mes.writes(), [])

    def test_unknown_status_and_order_identity_mismatch_block(self):
        for field, value in (('status', {'code': 99}), ('code', 'OTHER')):
            mes = self.mes_fixture()
            mes.orders['GD-0001'][field] = value
            with self.subTest(field=field):
                self.assertFalse(cleanup.discover(mes)['apply_allowed'])

    def test_task_status_zero_is_not_a_valid_inactive_sibling(self):
        mes = self.mes_fixture(165)
        mes.tasks[0]['taskStatus']['code'] = 0
        self.assertFalse(cleanup.discover(mes)['apply_allowed'])
        self.assertEqual(mes.writes(), [])

    def test_reported_quantity_missing_stays_null_and_invalid_values_block(self):
        row = self.mes_fixture(1).tasks[0]
        del row['progressReportOpenVO']['alreadyReportedAmount']
        self.assertIsNone(cleanup.task(row)['reported_quantity'])
        for amount in ('NaN', 'Infinity', '-1', 'bad', True):
            row['progressReportOpenVO']['alreadyReportedAmount'] = {'amount': amount}
            with self.subTest(amount=amount), self.assertRaises(cleanup.CleanupBlocked):
                cleanup.task(row)


class ApplyTests(ScopeTestCase):
    def run_apply(self, mes, snapshot=None):
        snapshot = snapshot or cleanup.discover(mes)
        events = []
        result = cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], events.append)
        return result, events

    def test_batches_are_unique_at_most_30_and_confirmed_by_order_and_task_readback(self):
        mes = self.mes_fixture(164)
        result, events = self.run_apply(mes)
        self.assertEqual(result['counts'], {'confirmed': 82})
        self.assertEqual([len(body['workOrderCodeList']) for body in mes.writes()], [30, 30, 22])
        codes = [code for body in mes.writes() for code in body['workOrderCodeList']]
        self.assertEqual(len(set(codes)), 82)
        self.assertTrue(all(body['operateReason'] == cleanup.REASON for body in mes.writes()))
        self.assertEqual(len(result['reverse_candidates']), 82)
        self.assertTrue(all(row['status_before'] == 3 for row in result['reverse_candidates']))
        self.assertEqual(events[0]['event'], 'task_sending')
        self.assertEqual(len([row for row in events if row['event'] == 'batch_sending']), 3)
        self.assertTrue(all(row['readback']['status'] == 5 for row in result['results']))

    def test_reviewed_digest_or_gate_mismatch_prevents_any_write(self):
        for count, expected in ((164, '0' * 64), (164, None), (2, 'gate_failed')):
            mes = self.mes_fixture(count)
            snapshot = cleanup.discover(mes)
            if expected == 'gate_failed':
                snapshot['apply_allowed'] = False
            with self.subTest(count=count, expected=expected), self.assertRaises(cleanup.CleanupBlocked):
                cleanup.apply_cleanup(mes, snapshot, snapshot['digest'] if expected == 'gate_failed' else expected, lambda _: None)
            self.assertEqual(mes.writes(), [])
            self.assertEqual(mes.task_writes(), [])

    def test_preflight_status_report_quantity_or_new_sibling_change_stops_before_write(self):
        for change in ('status', 'quantity', 'new_sibling', 'date'):
            mes = self.mes_fixture()
            snapshot = cleanup.discover(mes)
            if change == 'status':
                mes.tasks[0]['taskStatus']['code'] = 1
            elif change == 'quantity':
                mes.tasks[0]['progressReportOpenVO']['alreadyReportedAmount']['amount'] = '13'
            elif change == 'date':
                mes.orders['GD-0001']['createdAt'] = epoch('2026-09-02')
            else:
                new = copy.deepcopy(mes.tasks[0])
                new.update(taskId=999, taskCode='NEW', processCode='JG')
                mes.tasks.append(new)
            result, _ = self.run_apply(mes, snapshot)
            with self.subTest(change=change):
                self.assertEqual(mes.writes(), [])
                self.assertEqual(mes.task_writes(), [])
                self.assertEqual(sum(result['counts'].values()), 82)
                self.assertEqual(result['task_counts'], {'blocked': 1, 'not_sent': 163} if change == 'status'
                                 else {'blocked': 30, 'not_sent': 134})

    def test_partial_rejection_is_distinct_and_only_confirmed_orders_are_reverse_candidates(self):
        mes = self.mes_fixture()
        mes.fail = {'GD-0001', 'GD-0040'}
        result, _ = self.run_apply(mes)
        self.assertEqual(result['counts'], {'rejected': 2, 'confirmed': 80})
        self.assertEqual(len(mes.writes()), 3)
        self.assertEqual(len(result['reverse_candidates']), 80)

    def test_failed_reason_is_mapped_to_each_order_in_results_and_events_without_retries(self):
        mes = self.mes_fixture()
        mes.fail = {'GD-0001', 'GD-0040'}
        reasons = {'GD-0001': '工单存在未完成的生产任务，不能关闭', 'GD-0040': '工单存在未完成的检验任务'}
        snapshot = cleanup.discover(mes)
        def send(path, body):
            response = mes(path, body)
            if path == cleanup.CLOSE:
                response['unrelated_private_payload'] = 'synthetic-secret-not-for-output'
                for entry in response['data']['failResults']:
                    entry['failedReason'] = reasons[entry['workOrderCode']]
            return response
        events = []
        result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], events.append)
        self.assertEqual(result['counts'], {'rejected': 2, 'confirmed': 80})
        self.assertEqual(len(mes.writes()), 3)
        self.assertEqual({row['work_order_code']: row['failed_reason'] for row in result['results']
                          if row['outcome'] == 'rejected'}, reasons)
        self.assertEqual({row['work_order_code']: row['failed_reason'] for row in events
                          if row['event'] == 'order_result' and row['outcome'] == 'rejected'}, reasons)
        self.assertTrue(all('failed_reason' not in row for row in result['results'] if row['outcome'] == 'confirmed'))
        self.assertNotIn('synthetic-secret-not-for-output', json.dumps([result, events]))

    def test_failed_reason_survives_uncertain_readback_without_replacing_diagnostic(self):
        mes = self.mes_fixture()
        mes.fail = {'GD-0001'}
        snapshot = cleanup.discover(mes)
        def send(path, body):
            if path == cleanup.BASE_DETAIL and mes.writes() and body['workOrderCode'] == 'GD-0001':
                raise cleanup.CleanupBlocked('mes_result_unavailable:base_detail:timeout')
            response = mes(path, body)
            if path == cleanup.CLOSE:
                response['data']['failResults'][0]['failedReason'] = '工单尚有未完成任务'
            return response
        result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], lambda _: None)
        first = result['results'][0]
        self.assertEqual((first['outcome'], first['failed_reason']), ('uncertain', '工单尚有未完成任务'))
        self.assertEqual(first['reason'], 'mes_result_unavailable:base_detail:timeout')
        self.assertEqual(len(mes.writes()), 1)
        self.assertEqual(result['counts'], {'uncertain': 1, 'confirmed': 29, 'not_sent': 52})

    def test_failed_reason_sanitizes_secrets_urls_controls_and_bounds_text(self):
        source = ('工单不能关闭\n\x00 access_token=TOKEN_PRIVATE appSecret: SECRET_PRIVATE '
                  '"api_key": "API_PRIVATE" Authorization: Bearer BEARER_PRIVATE Basic BASIC_PRIVATE '
                  'https://private.invalid/path?token=URL_PRIVATE www.hidden.invalid '
                  'password PASSWORD_PRIVATE ' + '未完成任务 ' * 100)
        payload = {'code': 200, 'data': {'failAmount': 1, 'failResults': [
            {'workOrderCode': 'GD-1', 'failedReason': source}]}}
        reason = cleanup.failed_reasons(payload, ['GD-1'])['GD-1']
        self.assertTrue(reason.startswith('工单不能关闭'))
        self.assertIn('未完成任务', reason)
        self.assertLessEqual(len(reason), 200)
        self.assertNotIn('\n', reason)
        self.assertNotIn('\x00', reason)
        for secret in ('TOKEN_PRIVATE', 'SECRET_PRIVATE', 'API_PRIVATE', 'BEARER_PRIVATE', 'BASIC_PRIVATE',
                       'URL_PRIVATE', 'PASSWORD_PRIVATE', 'private.invalid', 'hidden.invalid'):
            self.assertNotIn(secret, reason)

    def test_absent_or_nonstring_failed_reason_remains_empty_without_stringifying_payload(self):
        for entry in ({}, {'failedReason': None}, {'failedReason': 3},
                      {'failedReason': ['synthetic-secret']}, {'failedReason': {'secret': 'synthetic-secret'}}):
            with self.subTest(entry=entry):
                payload = {'code': 200, 'data': {'failAmount': 1, 'failResults': [
                    {'workOrderCode': 'GD-1', **entry}]}}
                self.assertEqual(cleanup.failed_reasons(payload, ['GD-1']), {'GD-1': ''})

    def test_timeout_is_not_retried_and_later_batches_are_not_sent(self):
        mes = self.mes_fixture()
        mes.write_exception = TimeoutError('secret-synthetic-token')
        result, events = self.run_apply(mes)
        self.assertEqual(len(mes.writes()), 1)
        self.assertEqual(result['counts'], {'uncertain': 30, 'not_sent': 52})
        self.assertNotIn('secret-synthetic-token', json.dumps([result, events]))

    def test_success_http_or_incomplete_ack_without_final_readback_is_not_proof(self):
        cases = [
            {'code': 200}, {'code': 200, 'data': {}},
            {'code': 200, 'data': {'failAmount': 1, 'failResults': []}},
            {'code': 200, 'data': {'failAmount': 1, 'failResults': [{'workOrderCode': 'FOREIGN'}]}},
            {'code': 200, 'needCheck': 1, 'data': {'failAmount': 0, 'failResults': []}},
        ]
        for payload in cases:
            mes = self.mes_fixture()
            mes.fail = set(mes.orders)
            mes.ack_override = payload
            result, _ = self.run_apply(mes)
            with self.subTest(payload=payload):
                self.assertEqual(len(mes.writes()), 1)
                self.assertEqual(result['counts'], {'uncertain': 30, 'not_sent': 52})

    def test_closed_order_with_still_open_tasks_is_uncertain(self):
        mes = self.mes_fixture()
        mes.closed_task_status = 2
        result, _ = self.run_apply(mes)
        self.assertEqual(result['counts'], {'uncertain': 30, 'not_sent': 52})
        self.assertEqual(len(mes.writes()), 1)

    def test_readback_identity_or_part_change_is_uncertain_not_confirmed(self):
        for changed in ('id', 'part', 'process', 'task_code'):
            mes = self.mes_fixture()

            def mutate(fake, codes):
                if changed == 'id':
                    fake.orders[codes[0]]['id'] = 999
                elif changed == 'part':
                    fake.tasks[0]['progressReportOpenVO']['materialInfo']['baseInfo']['code'] = 'OTHER'
                elif changed == 'process':
                    fake.tasks[0]['processCode'] = 'JG'
                else:
                    fake.tasks[0]['taskCode'] = 'OTHER-TASK'

            mes.after_write = mutate
            result, _ = self.run_apply(mes)
            with self.subTest(changed=changed):
                self.assertEqual(result['results'][0]['outcome'], 'uncertain')
                self.assertEqual(len(mes.writes()), 1)

    def test_lagging_search_list_does_not_override_direct_closed_state(self):
        mes = self.mes_fixture()
        mes.lag_task_list = True
        result, _ = self.run_apply(mes)
        self.assertEqual(result['counts'], {'confirmed': 82})
        self.assertEqual(len(mes.writes()), 3)
        self.assertEqual(mes.list_snapshot[0]['taskStatus']['code'], 2)
        self.assertEqual(mes.tasks[0]['taskStatus']['code'], 4)
        self.assertTrue(all(state['status'] in (4, 5) for row in result['results']
                            for state in row['readback']['task_states']))
        # Discovery plus bounded per-order preflights; stale list state never
        # replaces the direct detail evidence that tasks finished successfully.
        self.assertLessEqual(sum(path == cleanup.TASK_LIST for path, _ in mes.calls), 333)

    def test_direct_task_status_preflight_blocks_when_search_list_is_stale(self):
        mes = self.mes_fixture()
        snapshot = cleanup.discover(mes)
        mes.task_detail_status[1] = 4
        result, _ = self.run_apply(mes, snapshot)
        self.assertEqual(mes.writes(), [])
        self.assertEqual(mes.task_writes(), [])
        self.assertEqual(sum(result['counts'].values()), 82)
        self.assertEqual(result['task_counts'], {'blocked': 1, 'not_sent': 163})

    def test_direct_task_identity_must_match_even_when_list_matches(self):
        for field, value in (('taskId', 999), ('taskCode', 'OTHER'),
                             ('relatedWorkOrderId', 999), ('relatedWorkOrderCode', 'OTHER')):
            mes = self.mes_fixture()
            snapshot = cleanup.discover(mes)

            def send(path, body):
                result = mes(path, body)
                if path == cleanup.TASK_DETAIL and body['taskId'] == 1:
                    result['data'][field] = value
                return result

            result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], lambda _: None)
            with self.subTest(field=field):
                self.assertEqual(mes.writes(), [])
                self.assertEqual(mes.task_writes(), [])
                self.assertEqual(sum(result['counts'].values()), 82)
                self.assertEqual(result['task_counts'], {'blocked': 1, 'not_sent': 163})

    def test_direct_readback_permission_failure_stops_without_retry_or_secret_output(self):
        mes = self.mes_fixture()
        snapshot = cleanup.discover(mes)

        def send(path, body):
            result = mes(path, body)
            if path == cleanup.TASK_DETAIL and mes.writes():
                return {'code': 403, 'message': 'secret-synthetic-token'}
            return result

        result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], lambda _: None)
        self.assertEqual(len(mes.writes()), 1)
        self.assertEqual(result['counts'], {'uncertain': 30, 'not_sent': 52})
        self.assertNotIn('secret-synthetic-token', json.dumps(result))


class TaskFinalizationTests(ScopeTestCase):
    def snapshot(self, mes, *, force_finish=False):
        with patch('sys.stderr', new=io.StringIO()):
            return cleanup.discover(mes, force_finish=force_finish)

    def run_apply(self, mes, snapshot=None, *, force_finish=False, max_tasks=None):
        snapshot = snapshot or self.snapshot(mes, force_finish=force_finish)
        events, progress = [], io.StringIO()
        with patch('sys.stderr', new=progress):
            result = cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], events.append,
                                           force_finish=force_finish, max_tasks=max_tasks)
        return result, events, progress.getvalue()

    def test_manifest_assigns_actions_by_state_even_when_reported_quantity_disagrees(self):
        mes = self.mes_fixture(5, 1)
        for row, state, amount in zip(mes.tasks, (1, 2, 3, 4, 5), ('12', '0', '0', '8', '0')):
            row['taskStatus']['code'] = state
            row['progressReportOpenVO']['alreadyReportedAmount']['amount'] = amount
        snapshot = self.snapshot(mes)
        self.assertTrue(snapshot['apply_allowed'])
        self.assertEqual(snapshot['action_counts'], {'cancel': 1, 'finish': 1, 'resume_finish': 1, 'none': 2})
        self.assertEqual(snapshot['state_counts'], {str(i): 1 for i in range(1, 6)})
        self.assertEqual([o['tasks'][0]['action'] for o in snapshot['orders']],
                         ['cancel', 'finish', 'resume_finish', 'none', 'none'])
        del mes.tasks[0]['progressReportOpenVO']['alreadyReportedAmount']
        unknown = self.snapshot(mes)
        self.assertFalse(unknown['apply_allowed'])
        self.assertEqual(unknown['orders'][0]['tasks'][0]['action'], 'cancel')
        self.assertTrue(any(row['reason'] == 'reported_quantity_unknown' for row in unknown['blockers']))
        with self.assertRaises(cleanup.CleanupBlocked):
            cleanup.apply_cleanup(mes, unknown, unknown['digest'], lambda _: None)
        self.assertFalse(mes.task_writes())
        self.assertFalse(mes.writes())

    def test_finish_cancel_payloads_are_one_shot_before_closing_only_final_tasks(self):
        mes = self.mes_fixture(162, 1)
        for row in mes.tasks[75:]:
            row['taskStatus']['code'] = 1
            row['progressReportOpenVO']['alreadyReportedAmount']['amount'] = '0'
        snapshot = self.snapshot(mes)
        self.assertEqual(snapshot['action_counts'], {'cancel': 87, 'finish': 75, 'resume_finish': 0, 'none': 0})
        result, events, progress = self.run_apply(mes, snapshot)
        self.assertEqual(result['task_counts'], {'confirmed': 162})
        self.assertEqual(result['counts'], {'confirmed': 162})
        self.assertTrue(result['cancellation_irreversible'])
        writes = mes.task_writes()
        self.assertEqual(len(writes), 162)
        self.assertEqual(len({body['taskId'] for _, body in writes}), 162)
        self.assertEqual(sum(path == cleanup.FINISH for path, _ in writes), 75)
        self.assertEqual(sum(path == cleanup.CANCEL for path, _ in writes), 87)
        for path, body in writes:
            if path == cleanup.FINISH:
                self.assertEqual(set(body), {'taskId', 'operateTime', 'forceFinish'})
                self.assertIs(body['forceFinish'], False)
                self.assertIs(type(body['operateTime']), int)
                self.assertGreater(body['operateTime'], 0)
            else:
                self.assertEqual(set(body), {'taskId'})
        paths = [path for path, _ in mes.calls]
        self.assertGreater(paths.index(cleanup.CLOSE), max(index for index, path in enumerate(paths)
                                                         if path in (cleanup.FINISH, cleanup.CANCEL)))
        self.assertTrue(all(state in (4, 5) for batch in mes.close_states for states in batch.values() for state in states))
        self.assertEqual(len([row for row in events if row['event'] == 'task_result']), 162)
        updates = [json.loads(line) for line in progress.splitlines() if json.loads(line)['event'] == 'task_progress']
        self.assertEqual([row['processed'] for row in updates], [30, 60, 90, 120, 150, 162])

    def test_action_requires_its_own_final_readback_state_and_uncertainty_stops_immediately(self):
        for action, reported, wrong_state in (('finish', '1', 5), ('cancel', '0', 4)):
            with self.subTest(action=action):
                mes = self.mes_fixture()
                mes.tasks[0]['taskStatus']['code'] = 2 if action == 'finish' else 1
                mes.tasks[0]['progressReportOpenVO']['alreadyReportedAmount']['amount'] = reported
                mes.task_final_states[1] = wrong_state
                result, _, _ = self.run_apply(mes)
                first = result['task_results'][0]
                self.assertEqual((first['action'], first['outcome']), (action, 'uncertain'))
                self.assertEqual(result['task_counts'], {'uncertain': 1, 'not_sent': 163})
                self.assertEqual(len(mes.task_writes()), 1)
                self.assertFalse(mes.writes())
                self.assertEqual(result['reverse_candidates'], [])

    def test_explicit_rejection_and_needcheck_preserve_safe_evidence_and_skip_nonfinal_order(self):
        for code, need_check, expected_reason in ((400, None, 'mes_rejected'),
                                                 (200, 1, 'mes_confirmation_required'),
                                                 (3500060, None, 'no_permission')):
            with self.subTest(code=code, need_check=need_check):
                mes = self.mes_fixture()
                mes.task_rejections[1] = {'code': code, 'needCheck': need_check, 'subCode': 'SYNTHETIC_REJECT',
                    'message': '暂停中的任务不能完工 ' + '需要人工处理 ' * 30 + ' access_token=PRIVATE https://private.invalid'}
                result, _, _ = self.run_apply(mes)
                first = result['task_results'][0]
                self.assertEqual((first['outcome'], first['reason'], first['mes_code']), ('rejected', expected_reason, code))
                self.assertEqual(first['mes_sub_code'], 'SYNTHETIC_REJECT')
                self.assertTrue(first['mes_message'].startswith('暂停中的任务不能完工'))
                self.assertLessEqual(len(first['mes_message']), 80)
                self.assertNotIn('PRIVATE', str(first))
                self.assertEqual(result['task_counts'], {'rejected': 1, 'confirmed': 163})
                self.assertEqual(result['counts'], {'skipped_tasks_not_final': 1, 'confirmed': 81})
                self.assertEqual(len(mes.task_writes()), 164)
                self.assertNotIn('GD-0001', [code for batch in mes.writes() for code in batch['workOrderCodeList']])

    def test_ten_identical_consecutive_rejections_stop_before_next_task(self):
        mes = self.mes_fixture()
        mes.task_ack_override = {'code': 400, 'subCode': 'SAME', 'message': '任务状态不允许完工'}
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'rejected': 10, 'not_sent': 154})
        self.assertEqual(len(mes.task_writes()), 10)
        self.assertFalse(mes.writes())
        self.assertEqual(result['reverse_candidates'], [])

    def test_different_rejection_resets_consecutive_stop_counter(self):
        mes = self.mes_fixture()
        for task_id in range(1, 12):
            mes.task_rejections[task_id] = {'code': 400, 'subCode': 'SYNTHETIC',
                                          'message': '不同的拒绝原因' if task_id == 10 else '相同拒绝原因'}
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'rejected': 11, 'confirmed': 153})
        self.assertEqual(len(mes.task_writes()), 164)
        self.assertTrue(mes.writes())

    def test_connect_timeout_is_not_sent_but_other_lost_response_is_uncertain_without_retry(self):
        for error, outcome in ((cleanup.CleanupConnectTimeout('mes_result_unavailable:finish:connect_timeout'), 'not_sent'),
                               (requests.ReadTimeout('synthetic-token'), 'uncertain')):
            with self.subTest(outcome=outcome):
                mes = self.mes_fixture()
                mes.task_write_exception = error
                result, events, _ = self.run_apply(mes)
                self.assertEqual(result['task_results'][0]['outcome'], outcome)
                self.assertEqual(len(mes.task_writes()), 1)
                self.assertFalse(mes.writes())
                self.assertNotIn('synthetic-token', json.dumps([result, events]))
                self.assertEqual(result['reverse_candidates'], [])

    def test_task_preflight_status_change_is_blocked_before_task_write(self):
        mes = self.mes_fixture()
        snapshot = self.snapshot(mes)
        mes.task_detail_status[1] = 4
        result, _, _ = self.run_apply(mes, snapshot)
        self.assertEqual(result['task_results'][0]['outcome'], 'blocked')
        self.assertFalse(mes.task_writes())
        self.assertFalse(mes.writes())

    def test_missing_or_wrong_detail_process_and_part_blocks_before_any_task_write(self):
        mutations = [
            lambda row: row.pop('relatedProcessCode'),
            lambda row: row.update(relatedProcessCode='JG'),
            lambda row: row.update(processCode='JG'),
            lambda row: row.pop('workOrderMainOutputMaterial'),
            lambda row: row.update(workOrderMainOutputMaterial={}),
            lambda row: row.update(workOrderMainOutputMaterial={'code': 'OTHER-PART'}),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                mes = self.mes_fixture()
                snapshot = self.snapshot(mes)
                def send(path, body):
                    response = mes(path, body)
                    if path == cleanup.TASK_DETAIL and body['taskId'] == 1:
                        mutate(response['data'])
                    return response
                result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], lambda _: None)
                self.assertEqual(result['task_results'][0]['outcome'], 'blocked')
                self.assertFalse(mes.task_writes())
                self.assertFalse(mes.writes())

    def test_new_report_before_irreversible_cancel_blocks_without_cancelling(self):
        mes = self.mes_fixture()
        mes.tasks[0]['taskStatus']['code'] = 1
        mes.tasks[0]['progressReportOpenVO']['alreadyReportedAmount']['amount'] = '0'
        snapshot = self.snapshot(mes)
        group_reads = 0
        def send(path, body):
            nonlocal group_reads
            if path == cleanup.TASK_LIST and body.get('workOrderIdList') == [1]:
                group_reads += 1
                if group_reads == 2:
                    mes.tasks[0]['progressReportOpenVO']['alreadyReportedAmount']['amount'] = '1'
            return mes(path, body)
        result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], lambda _: None)
        self.assertGreaterEqual(group_reads, 2)
        self.assertEqual((result['task_results'][0]['action'], result['task_results'][0]['outcome']), ('cancel', 'blocked'))
        self.assertFalse(mes.task_writes())
        self.assertFalse(mes.writes())

    def test_needcheck_with_changed_state_remains_rejected_without_retransmission(self):
        mes = self.mes_fixture(1, 1)
        mes.task_ack_override = {'code': 200, 'needCheck': 1, 'message': '弱管控需要确认'}
        mes.task_after_write = lambda fake, row: row['taskStatus'].update(code=4)
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'rejected': 1})
        self.assertEqual(result['task_results'][0]['reason'], 'mes_confirmation_required')
        self.assertEqual(len(mes.task_writes()), 1)
        self.assertEqual(result['counts'], {'confirmed': 1})

    def test_new_sibling_after_finalization_blocks_only_affected_order_in_phase_two(self):
        mes = self.mes_fixture()
        def after(fake, row):
            if row['taskId'] == 164:
                sibling = copy.deepcopy(fake.tasks[0])
                sibling.update(taskId=999, taskCode='UNREVIEWED-SIBLING')
                sibling['taskStatus']['code'] = 2
                fake.tasks.append(sibling)
        mes.task_after_write = after
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'confirmed': 164})
        self.assertEqual(result['counts'], {'blocked': 1, 'confirmed': 81})
        self.assertNotIn('GD-0001', [code for body in mes.writes() for code in body['workOrderCodeList']])
        self.assertEqual(len(result['reverse_candidates']), 81)


class StateAwareFinalizationTests(ScopeTestCase):
    snapshot = TaskFinalizationTests.snapshot
    run_apply = TaskFinalizationTests.run_apply

    def test_paused_task_resumes_then_finishes_with_direct_readback_between_single_writes(self):
        mes = self.mes_fixture(1, 1)
        mes.tasks[0]['taskStatus']['code'] = 3
        mes.tasks[0]['progressReportOpenVO']['alreadyReportedAmount']['amount'] = '0'
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'confirmed': 1})
        self.assertEqual(result['counts'], {'confirmed': 1})
        self.assertEqual([path for path, _ in mes.task_writes()], [cleanup.RESUME, cleanup.FINISH])
        resume_body, finish_body = [body for _, body in mes.task_writes()]
        self.assertEqual(set(resume_body), {'taskId', 'operateTime'})
        self.assertEqual(set(finish_body), {'taskId', 'operateTime', 'forceFinish'})
        self.assertIs(finish_body['forceFinish'], False)
        self.assertTrue(all(type(body['operateTime']) is int and body['operateTime'] > 0
                            for body in (resume_body, finish_body)))
        paths = [path for path, _ in mes.calls]
        self.assertEqual(paths[paths.index(cleanup.RESUME) + 1], cleanup.TASK_DETAIL)
        self.assertEqual(paths[paths.index(cleanup.FINISH) + 1], cleanup.TASK_DETAIL)
        self.assertLess(paths.index(cleanup.RESUME), paths.index(cleanup.FINISH))
        self.assertNotIn(cleanup.CANCEL, paths)
        self.assertEqual([step['outcome'] for step in result['task_results'][0]['step_results']],
                         ['confirmed', 'confirmed'])

    def test_rejected_resume_never_finishes_that_task_but_other_orders_continue(self):
        mes = self.mes_fixture(2, 1)
        mes.tasks[0]['taskStatus']['code'] = 3
        mes.task_rejections[(1, cleanup.RESUME)] = {'code': 400, 'subCode': 'RESUME_DENIED', 'message': '继续失败'}
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'rejected': 1, 'confirmed': 1})
        self.assertEqual(result['task_results'][0]['mes_sub_code'], 'RESUME_DENIED')
        self.assertEqual([(path, body['taskId']) for path, body in mes.task_writes()],
                         [(cleanup.RESUME, 1), (cleanup.FINISH, 2)])
        self.assertEqual(result['counts'], {'skipped_tasks_not_final': 1, 'confirmed': 1})
        self.assertEqual(mes.tasks[0]['taskStatus']['code'], 3)

    def test_resume_wrong_readback_is_uncertain_and_stops_task_stage_without_compensation(self):
        mes = self.mes_fixture(2, 1)
        mes.tasks[0]['taskStatus']['code'] = 3
        mes.task_final_states[(1, cleanup.RESUME)] = 3
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'uncertain': 1, 'not_sent': 1})
        self.assertEqual([path for path, _ in mes.task_writes()], [cleanup.RESUME])
        self.assertFalse(mes.writes())
        self.assertTrue(result['stop_reason'])

    def test_finish_rejection_after_resume_keeps_running_state_and_never_repeats_either_write(self):
        mes = self.mes_fixture(1, 1)
        mes.tasks[0]['taskStatus']['code'] = 3
        mes.task_rejections[(1, cleanup.FINISH)] = {'code': 400, 'subCode': 'FINISH_DENIED', 'message': '完工失败'}
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'rejected': 1})
        self.assertEqual(mes.tasks[0]['taskStatus']['code'], 2)
        self.assertEqual([path for path, _ in mes.task_writes()], [cleanup.RESUME, cleanup.FINISH])
        self.assertEqual([step['outcome'] for step in result['task_results'][0]['step_results']],
                         ['confirmed', 'rejected'])
        self.assertFalse(mes.writes())

    def test_resume_no_permission_is_rejected_once_and_never_followed_by_finish(self):
        mes = self.mes_fixture(1, 1)
        mes.tasks[0]['taskStatus']['code'] = 3
        mes.task_rejections[(1, cleanup.RESUME)] = {'code': 3500060, 'message': '无权限'}
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_results'][0]['reason'], 'no_permission')
        self.assertEqual(result['task_results'][0]['outcome'], 'rejected')
        self.assertEqual([path for path, _ in mes.task_writes()], [cleanup.RESUME])

    def test_uncertain_task_does_not_prevent_closing_a_different_already_final_order(self):
        mes = self.mes_fixture(2, 1)
        mes.tasks[1]['taskStatus']['code'] = 4
        mes.task_write_exception = requests.ReadTimeout('private provider error')
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'already_final': 1, 'uncertain': 1})
        self.assertTrue(result['stop_reason'])
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']], ['GD-0002'])
        self.assertEqual(result['counts'], {'skipped_tasks_not_final': 1, 'confirmed': 1})
        self.assertEqual([row['work_order_code'] for row in result['reverse_candidates']], ['GD-0002'])

    def test_not_sent_task_still_allows_closing_an_already_final_order(self):
        mes = self.mes_fixture(2, 1)
        mes.tasks[1]['taskStatus']['code'] = 5
        mes.task_write_exception = cleanup.CleanupConnectTimeout('mes_result_unavailable:finish:connect_timeout')
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'already_final': 1, 'not_sent': 1})
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']], ['GD-0002'])
        self.assertEqual(len(mes.task_writes()), 1)

    def test_ten_same_rejections_stop_remaining_tasks_but_close_preexisting_final_orders(self):
        mes = self.mes_fixture(12, 1)
        mes.tasks[10]['taskStatus']['code'] = 4
        mes.task_ack_override = {'code': 400, 'subCode': 'SAME', 'message': '相同原因'}
        result, _, _ = self.run_apply(mes)
        self.assertEqual(result['task_counts'], {'already_final': 1, 'rejected': 10, 'not_sent': 1})
        self.assertEqual(result['stop_reason'], 'consecutive_rejections')
        self.assertEqual(len(mes.task_writes()), 10)
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']], ['GD-0011'])
        self.assertEqual(result['rejection_reasons'][0]['count'], 10)

    def test_final_tasks_and_already_closed_orders_are_idempotent_success_skips(self):
        mes = self.mes_fixture(2, 1)
        mes.tasks[0]['taskStatus']['code'] = 4
        mes.tasks[1]['taskStatus']['code'] = 5
        mes.orders['GD-0002']['status']['code'] = 5
        snapshot = self.snapshot(mes)
        self.assertEqual([o['close_eligible'] for o in snapshot['orders']], [True, False])
        result, _, _ = self.run_apply(mes, snapshot)
        self.assertEqual(result['task_counts'], {'already_final': 2})
        self.assertEqual(result['counts'], {'confirmed': 1, 'already_closed': 1})
        self.assertFalse(mes.task_writes())
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']], ['GD-0001'])
        self.assertEqual([row['work_order_code'] for row in result['reverse_candidates']], ['GD-0001'])

    def test_unknown_reported_quantity_blocks_even_an_already_final_task(self):
        mes = self.mes_fixture(1, 1)
        mes.tasks[0]['taskStatus']['code'] = 4
        del mes.tasks[0]['progressReportOpenVO']['alreadyReportedAmount']
        snapshot = self.snapshot(mes)
        self.assertFalse(snapshot['apply_allowed'])
        self.assertEqual(snapshot['orders'][0]['tasks'][0]['action'], 'none')
        self.assertEqual(snapshot['blockers'][0]['reason'], 'reported_quantity_unknown')

    def test_forged_snapshot_cannot_expand_fixed_scope_even_with_recomputed_digest(self):
        mes = self.mes_fixture(2, 1)
        snapshot = self.snapshot(mes)
        mes.scope = mes.scope[:1]
        mes.calls.clear()
        with self.assertRaises(cleanup.CleanupBlocked):
            cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], lambda _: None)
        self.assertFalse(mes.calls)

    def test_wj_prefix_is_never_authorized_even_by_an_injected_fixture(self):
        mes = self.mes_fixture(1, 1)
        code = 'WJ-ZS-20260801-1-1'
        order = mes.orders.pop('GD-0001')
        order['code'] = code
        mes.orders[code] = order
        mes.tasks[0]['workOrderCode'] = code
        mes.scope[0]['work_order_code'] = code
        mes.scope[0]['tasks'][0]['work_order_code'] = code
        result = self.snapshot(mes)
        self.assertFalse(result['apply_allowed'])
        self.assertEqual(result['blockers'][0]['reason'], 'order_outside_scope')
        self.assertFalse(mes.task_writes())

    def test_fixture_identity_changes_are_blocked_before_any_task_mutation(self):
        for field, value in (('taskId', 999), ('taskCode', 'UNREVIEWED-TASK'), ('processCode', 'JG')):
            mes = self.mes_fixture(1, 1)
            mes.tasks[0][field] = value
            snapshot = self.snapshot(mes)
            self.assertFalse(snapshot['apply_allowed'])
            self.assertFalse(mes.task_writes())
            self.assertFalse(mes.writes())


class ForceFinishTests(ScopeTestCase):
    snapshot = TaskFinalizationTests.snapshot
    run_apply = TaskFinalizationTests.run_apply

    def test_force_option_changes_only_finish_payload_for_running_and_resumed_tasks(self):
        for force in (False, True):
            with self.subTest(force=force):
                mes = self.mes_fixture(3, 1)
                for row, state in zip(mes.tasks, (1, 2, 3)):
                    row['taskStatus']['code'] = state
                snapshot = self.snapshot(mes, force_finish=force)
                result, _, _ = self.run_apply(mes, snapshot, force_finish=force)
                self.assertIs(snapshot['force_finish'], force)
                self.assertIs(result['force_finish'], force)
                self.assertIsNone(result['max_tasks'])
                self.assertEqual(result['task_counts'], {'confirmed': 3})
                self.assertEqual([path for path, _ in mes.task_writes()],
                                 [cleanup.CANCEL, cleanup.FINISH, cleanup.RESUME, cleanup.FINISH])
                for path, body in mes.task_writes():
                    if path == cleanup.FINISH:
                        self.assertEqual(set(body), {'taskId', 'operateTime', 'forceFinish'})
                        self.assertIs(body['forceFinish'], force)
                    elif path == cleanup.RESUME:
                        self.assertEqual(set(body), {'taskId', 'operateTime'})
                    else:
                        self.assertEqual(set(body), {'taskId'})
                    self.assertNotIn('skipWeakControlRule', body)
                    self.assertNotIn('operatorId', body)

    def test_force_flag_changes_plan_digest_but_never_the_fixed_scope_digest(self):
        mes = self.mes_fixture(1, 1)
        normal = self.snapshot(mes)
        forced = self.snapshot(mes, force_finish=True)
        self.assertEqual(normal['orders'], forced['orders'])
        self.assertNotEqual(normal['digest'], forced['digest'])
        self.assertEqual(normal['digest'], cleanup.plan_digest(normal['orders'], force_finish=False))
        self.assertEqual(forced['digest'], cleanup.plan_digest(forced['orders'], force_finish=True))
        self.assertEqual(normal['scope_digest'], forced['scope_digest'])
        self.assertNotEqual(normal['digest'], cleanup.digest(normal['orders']))

    def test_force_option_or_digest_mismatch_is_rejected_before_any_mes_read_or_write(self):
        for dry_force, apply_force in ((False, True), (True, False)):
            with self.subTest(dry_force=dry_force, apply_force=apply_force):
                mes = self.mes_fixture(1, 1)
                snapshot = self.snapshot(mes, force_finish=dry_force)
                mes.calls.clear()
                with self.assertRaises(cleanup.CleanupBlocked):
                    cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], lambda _: None,
                                          force_finish=apply_force)
                self.assertEqual(mes.calls, [])
        mes = self.mes_fixture(1, 1)
        snapshot = self.snapshot(mes, force_finish=True)
        mes.calls.clear()
        with self.assertRaises(cleanup.CleanupBlocked):
            cleanup.apply_cleanup(mes, snapshot, cleanup.plan_digest(snapshot['orders'], force_finish=False),
                                  lambda _: None, force_finish=True)
        self.assertEqual(mes.calls, [])

    def test_invalid_max_tasks_is_rejected_before_read_or_write(self):
        mes = self.mes_fixture(1, 1)
        snapshot = self.snapshot(mes, force_finish=True)
        mes.calls.clear()
        for limit in (0, -1, True, False, 1.0, '1', []):
            with self.subTest(limit=limit), self.assertRaises(cleanup.CleanupBlocked):
                cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], lambda _: None,
                                      force_finish=True, max_tasks=limit)
            self.assertEqual(mes.calls, [])

    def test_max_one_selects_first_active_task_and_only_its_order_can_close(self):
        mes = self.mes_fixture(5, 1)
        mes.tasks[0]['taskStatus']['code'] = 4
        mes.tasks[1]['taskStatus']['code'] = 5
        mes.orders['GD-0002']['status']['code'] = 5
        result, _, _ = self.run_apply(mes, force_finish=True, max_tasks=1)
        self.assertEqual([(path, body['taskId']) for path, body in mes.task_writes()], [(cleanup.FINISH, 3)])
        self.assertEqual(result['task_counts'], {'already_final': 2, 'confirmed': 1, 'not_attempted': 2})
        self.assertEqual(result['counts'], {'not_attempted': 3, 'already_closed': 1, 'confirmed': 1})
        self.assertEqual(result['max_tasks'], 1)
        self.assertIsNone(result['stop_reason'])
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']], ['GD-0003'])
        self.assertEqual([row['work_order_code'] for row in result['reverse_candidates']], ['GD-0003'])
        self.assertEqual(mes.orders['GD-0001']['status']['code'], 3)

    def test_max_one_does_not_close_selected_order_with_an_unprocessed_active_sibling(self):
        mes = self.mes_fixture(2, 2)
        result, _, _ = self.run_apply(mes, force_finish=True, max_tasks=1)
        self.assertEqual([(path, body['taskId']) for path, body in mes.task_writes()], [(cleanup.FINISH, 1)])
        self.assertEqual(result['task_counts'], {'confirmed': 1, 'not_attempted': 1})
        self.assertEqual(result['counts'], {'skipped_tasks_not_final': 1})
        self.assertEqual(mes.tasks[1]['taskStatus']['code'], 2)
        self.assertFalse(mes.writes())
        self.assertFalse(result['reverse_candidates'])

    def test_max_one_paused_task_is_one_logical_target_with_two_distinct_single_writes(self):
        mes = self.mes_fixture(2, 1)
        mes.tasks[0]['taskStatus']['code'] = 3
        result, _, _ = self.run_apply(mes, force_finish=True, max_tasks=1)
        self.assertEqual([(path, body['taskId']) for path, body in mes.task_writes()],
                         [(cleanup.RESUME, 1), (cleanup.FINISH, 1)])
        self.assertEqual(result['task_counts'], {'confirmed': 1, 'not_attempted': 1})
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']], ['GD-0001'])
        self.assertIs(mes.task_writes()[1][1]['forceFinish'], True)

    def test_max_above_target_count_is_allowed_without_fabricated_unattempted_rows(self):
        mes = self.mes_fixture(2, 1)
        result, _, _ = self.run_apply(mes, force_finish=True, max_tasks=100)
        self.assertEqual(result['task_counts'], {'confirmed': 2})
        self.assertEqual(result['counts'], {'confirmed': 2})
        self.assertEqual(len(mes.task_writes()), 2)

    def test_safety_stop_marks_only_selected_remaining_tasks_not_sent(self):
        mes = self.mes_fixture(3, 1)
        mes.task_write_exception = requests.ReadTimeout('synthetic-private-error')
        result, _, _ = self.run_apply(mes, force_finish=True, max_tasks=2)
        self.assertEqual(result['task_counts'], {'uncertain': 1, 'not_sent': 1, 'not_attempted': 1})
        by_id = {row['task_id']: row['outcome'] for row in result['task_results']}
        self.assertEqual(by_id, {'1': 'uncertain', '2': 'not_sent', '3': 'not_attempted'})
        self.assertEqual(len(mes.task_writes()), 1)
        self.assertFalse(mes.writes())

    def test_trial_close_stop_keeps_later_batch_outside_limit_not_attempted(self):
        failures = ((requests.ReadTimeout('synthetic-private-timeout'), 'uncertain'),
                    (cleanup.CleanupConnectTimeout('mes_result_unavailable:close:connect_timeout'), 'not_sent'))
        for error, outcome in failures:
            with self.subTest(outcome=outcome):
                mes = self.mes_fixture(32, 1)
                mes.write_exception = error
                result, _, _ = self.run_apply(mes, force_finish=True, max_tasks=1)
                self.assertEqual(result['task_counts'], {'confirmed': 1, 'not_attempted': 31})
                self.assertEqual(result['counts'], {outcome: 1, 'not_attempted': 31})
                orders = {row['work_order_code']: row['outcome'] for row in result['results']}
                self.assertEqual(orders['GD-0001'], outcome)
                self.assertEqual(orders['GD-0031'], 'not_attempted')
                self.assertEqual(orders['GD-0032'], 'not_attempted')
                self.assertTrue(all(value == 'not_attempted' for code, value in orders.items() if code != 'GD-0001'))
                self.assertEqual([body['taskId'] for _, body in mes.task_writes()], [1])
                self.assertEqual(len(mes.writes()), 1)
                self.assertEqual(mes.writes()[0]['workOrderCodeList'], ['GD-0001'])
                self.assertFalse(result['reverse_candidates'])

    def test_weak_confirmation_readback_failure_stays_explicit_rejection_without_retry(self):
        mes = self.mes_fixture(1, 1)
        snapshot = self.snapshot(mes, force_finish=True)
        mes.task_ack_override = {'code': 200, 'needCheck': 1, 'subCode': 'WEAK_CONTROL', 'message': '请再次确认'}
        def send(path, body):
            if path == cleanup.TASK_DETAIL and mes.task_writes():
                raise cleanup.CleanupBlocked('mes_result_unavailable:task_detail:timeout')
            return mes(path, body)
        result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], lambda _: None, force_finish=True)
        task = result['task_results'][0]
        self.assertEqual((task['outcome'], task['reason']), ('rejected', 'mes_confirmation_required'))
        self.assertEqual(task['mes_sub_code'], 'WEAK_CONTROL')
        self.assertEqual(task['readback_error'], 'mes_result_unavailable:task_detail:timeout')
        self.assertEqual(result['task_counts'], {'rejected': 1})
        self.assertEqual(len(mes.task_writes()), 1)
        self.assertFalse(mes.writes())

    def test_weak_resume_confirmation_never_sends_finish_even_if_task_became_running(self):
        mes = self.mes_fixture(1, 1)
        mes.tasks[0]['taskStatus']['code'] = 3
        mes.task_rejections[(1, cleanup.RESUME)] = {'code': 200, 'needCheck': 1}
        mes.task_after_write = lambda fake, row: row['taskStatus'].update(code=2)
        result, _, _ = self.run_apply(mes, force_finish=True)
        self.assertEqual(result['task_counts'], {'rejected': 1})
        self.assertEqual(result['task_results'][0]['reason'], 'mes_confirmation_required')
        self.assertEqual([path for path, _ in mes.task_writes()], [cleanup.RESUME])
        self.assertFalse(mes.writes())

    def test_ten_material_rejections_stop_forced_finishes_without_retransmission(self):
        mes = self.mes_fixture(14, 1)
        mes.task_ack_override = {'code': 1500159, 'message': '存在必投物料未投料'}
        result, _, _ = self.run_apply(mes, force_finish=True, max_tasks=12)
        self.assertEqual(result['task_counts'], {'rejected': 10, 'not_sent': 2, 'not_attempted': 2})
        self.assertEqual(result['stop_reason'], 'consecutive_rejections')
        self.assertEqual(len(mes.task_writes()), 10)
        self.assertEqual(len({body['taskId'] for _, body in mes.task_writes()}), 10)
        self.assertTrue(all(body['forceFinish'] is True for _, body in mes.task_writes()))
        self.assertEqual((result['rejection_reasons'][0]['mes_code'], result['rejection_reasons'][0]['count']),
                         (1500159, 10))
        self.assertFalse(mes.writes())

    def test_new_dry_run_after_trial_changes_digest_and_selects_next_remaining_task(self):
        mes = self.mes_fixture(3, 1)
        old = self.snapshot(mes, force_finish=True)
        self.run_apply(mes, old, force_finish=True, max_tasks=1)
        fresh = self.snapshot(mes, force_finish=True)
        self.assertNotEqual(old['digest'], fresh['digest'])
        before = len(mes.calls)
        with self.assertRaises(cleanup.CleanupBlocked):
            cleanup.apply_cleanup(mes, fresh, old['digest'], lambda _: None, force_finish=True, max_tasks=1)
        self.assertEqual(len(mes.calls), before)
        self.run_apply(mes, fresh, force_finish=True, max_tasks=1)
        self.assertEqual([body['taskId'] for _, body in mes.task_writes()], [1, 2])
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']],
                         ['GD-0001', 'GD-0002'])

    def test_force_and_limit_cannot_expand_authorized_fixture_scope(self):
        mes = self.mes_fixture(2, 1)
        snapshot = self.snapshot(mes, force_finish=True)
        mes.scope = mes.scope[:1]
        mes.calls.clear()
        with self.assertRaises(cleanup.CleanupBlocked):
            cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], lambda _: None,
                                  force_finish=True, max_tasks=1)
        self.assertEqual(mes.calls, [])


class FixedProductionScopeTests(unittest.TestCase):
    def test_checked_in_scope_matches_original_a3_digest_and_unique_162_order_task_pairs(self):
        scope = cleanup.load_scope()
        self.assertEqual(cleanup.digest(scope), '026b185eb4532bb6c72048af9b8dbe8746277d1e6653952f7e2023c81284e75b')
        self.assertEqual(len(scope), 162)
        self.assertEqual(len({row['work_order_id'] for row in scope}), 162)
        self.assertEqual(len({row['work_order_code'] for row in scope}), 162)
        self.assertEqual(len({task['task_id'] for row in scope for task in row['tasks']}), 162)
        self.assertTrue(all(not row['work_order_code'].startswith('WJ-') and cleanup.old_order(row) for row in scope))

    def test_tampered_or_missing_scope_is_blocked_before_any_mes_read(self):
        source = json.loads(cleanup.SCOPE_PATH.read_text())
        source['orders'][0]['tasks'][0]['task_id'] = '999'
        for fake in (Mock(read_text=Mock(return_value=json.dumps(source))),
                     Mock(read_text=Mock(side_effect=OSError('private-path')))):
            sender = Mock()
            with patch.object(cleanup, 'SCOPE_PATH', fake), self.assertRaises(cleanup.CleanupBlocked):
                cleanup.discover(sender)
            sender.assert_not_called()


class CommandTests(ScopeTestCase):
    def run_command(self, mes, *arguments):
        stream = io.StringIO()
        command = Command(stdout=stream, stderr=stream, no_color=True)
        options = vars(command.create_parser('manage.py', 'cleanup_legacy_injection_tasks').parse_args(arguments))
        with patch('production.management.commands.cleanup_legacy_injection_tasks.mes_sender', mes):
            command.handle(**options)
        return stream.getvalue()

    def test_default_and_explicit_dry_run_never_write_and_emit_audit_fields(self):
        for arguments in ((), ('--dry-run',)):
            mes = self.mes_fixture()
            output = self.run_command(mes, *arguments)
            records = [json.loads(line) for line in output.splitlines()]
            self.assertEqual(records[0]['mode'], 'dry_run')
            self.assertEqual(records[0]['task_count'], 164)
            self.assertIn('created_at', records[1])
            self.assertIn('part_no', records[1]['tasks'][0])
            self.assertEqual(mes.writes(), [])

    def test_force_finish_dry_run_is_read_only_and_exposes_its_distinct_digest(self):
        mes = self.mes_fixture(2, 1)
        normal = json.loads(self.run_command(mes).splitlines()[0])
        forced = json.loads(self.run_command(mes, '--force-finish').splitlines()[0])
        self.assertIs(normal['force_finish'], False)
        self.assertIs(forced['force_finish'], True)
        self.assertNotEqual(normal['digest'], forced['digest'])
        self.assertFalse(mes.task_writes())
        self.assertFalse(mes.writes())

    def test_force_finish_trial_command_passes_options_and_accepts_intentional_unattempted_tasks(self):
        mes = self.mes_fixture(3, 1)
        snapshot = cleanup.discover(mes, force_finish=True)
        output = self.run_command(mes, '--apply', '--force-finish', '--max-tasks', '1',
                                  '--expected-digest', snapshot['digest'])
        records = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(records[0]['max_tasks'], 1)
        self.assertIs(records[0]['force_finish'], True)
        result = records[-1]
        self.assertEqual(result['max_tasks'], 1)
        self.assertEqual(result['task_counts'], {'confirmed': 1, 'not_attempted': 2})
        self.assertEqual(result['counts'], {'confirmed': 1, 'not_attempted': 2})
        self.assertEqual(len(mes.task_writes()), 1)
        self.assertIs(mes.task_writes()[0][1]['forceFinish'], True)
        self.assertEqual([code for body in mes.writes() for code in body['workOrderCodeList']], ['GD-0001'])

    def test_invalid_trial_limit_stops_command_before_any_mes_read(self):
        for limit in (0, -1, True, 1.5):
            mes = Mock()
            command = Command(stdout=io.StringIO(), stderr=io.StringIO(), no_color=True)
            with self.subTest(limit=limit), \
                    patch('production.management.commands.cleanup_legacy_injection_tasks.mes_sender', mes), \
                    self.assertRaises(CommandError):
                command.handle(apply=True, dry_run=False, expected_digest='a' * 64,
                               force_finish=True, max_tasks=limit)
            mes.assert_not_called()

    def test_apply_without_digest_stops_before_any_read(self):
        mes = self.mes_fixture()
        with self.assertRaisesRegex(CommandError, 'expected-digest'):
            self.run_command(mes, '--apply')
        self.assertEqual(mes.calls, [])

    def test_apply_command_keeps_task_results_and_fails_when_only_task_stage_failed(self):
        snapshot = {'orders': [], 'excluded': [], 'digest': 'a' * 64,
                    'action_counts': {'finish': 1, 'cancel': 0}}
        for task_state in ('rejected', 'confirmed', 'already_final'):
            with self.subTest(task_state=task_state):
                result = {'counts': {'confirmed': 1}, 'task_counts': {task_state: 1},
                    'results': [{'work_order_code': 'GD-1', 'outcome': 'confirmed'}],
                    'task_results': [{'task_id': '1', 'action': 'finish', 'outcome': task_state}],
                    'cancellation_irreversible': True, 'reverse_candidates': []}
                stream = io.StringIO()
                command = Command(stdout=stream, stderr=io.StringIO(), no_color=True)
                with patch('production.management.commands.cleanup_legacy_injection_tasks.discover', return_value=snapshot), \
                        patch('production.management.commands.cleanup_legacy_injection_tasks.apply_cleanup', return_value=result):
                    if task_state == 'rejected':
                        with self.assertRaises(CommandError):
                            command.handle(apply=True, dry_run=False, expected_digest='a' * 64)
                    else:
                        command.handle(apply=True, dry_run=False, expected_digest='a' * 64)
                self.assertEqual(json.loads(stream.getvalue().splitlines()[-1]), result)

    def test_stop_reason_is_failure_even_with_only_already_final_and_closed_counts(self):
        snapshot = {'orders': [], 'excluded': [], 'digest': 'a' * 64}
        for stop_reason in (None, 'consecutive_rejections'):
            result = {'counts': {'already_closed': 1}, 'task_counts': {'already_final': 1},
                      'stop_reason': stop_reason}
            command = Command(stdout=io.StringIO(), stderr=io.StringIO(), no_color=True)
            with patch('production.management.commands.cleanup_legacy_injection_tasks.discover', return_value=snapshot), \
                    patch('production.management.commands.cleanup_legacy_injection_tasks.apply_cleanup', return_value=result):
                if stop_reason:
                    with self.assertRaises(CommandError):
                        command.handle(apply=True, dry_run=False, expected_digest='a' * 64)
                else:
                    command.handle(apply=True, dry_run=False, expected_digest='a' * 64)

    def test_read_exception_message_is_not_exposed(self):
        secret = 'secret-synthetic-token'
        with self.assertRaises(CommandError) as error:
            self.run_command(Mock(side_effect=RuntimeError(secret)))
        self.assertNotIn(secret, str(error.exception))

    def test_partial_apply_returns_failure_without_retry(self):
        mes = self.mes_fixture()
        snapshot = cleanup.discover(mes)
        mes.write_exception = TimeoutError('private-url')
        with self.assertRaisesRegex(CommandError, 'Do not retry'):
            self.run_command(mes, '--apply', '--expected-digest', snapshot['digest'])
        self.assertEqual(len(mes.writes()), 1)


class TransportTests(unittest.TestCase):
    def test_one_post_with_no_redirects_and_secret_exception_redaction(self):
        fake = ModuleType('inventory.mes')
        fake.MES_BASE_URL = 'https://synthetic.invalid'
        fake.MES_ROUTE_BASE = '/route'
        fake.get_app_access_token = Mock(return_value='synthetic-token')
        fake.get_access_token = Mock(side_effect=AssertionError('USER token path is forbidden'))
        with patch.dict(sys.modules, {'inventory.mes': fake}), patch('requests.post', side_effect=TimeoutError('synthetic-token')) as post, \
                patch.object(cleanup, 'MES_CALL_INTERVAL_SECONDS', 0), patch.object(cleanup, 'sleep'):
            with self.assertRaisesRegex(cleanup.CleanupBlocked, '^mes_result_unavailable:close:timeout$'):
                cleanup.mes_sender(cleanup.CLOSE, {'workOrderCodeList': ['GD-1'], 'operateReason': cleanup.REASON})
        post.assert_called_once()
        fake.get_app_access_token.assert_called_once()
        fake.get_access_token.assert_not_called()
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertEqual(post.call_args.kwargs['timeout'], (15, 60))
        self.assertNotIn('synthetic-token', post.call_args.args[0])

    def test_create_start_reverse_and_unrelated_routes_are_never_exposed(self):
        for path in ('/med/open/v2/work_order/_doimport', '/mfg/open/v2/produce_task/_start', cleanup.REVERSE_CLOSE):
            with self.subTest(path=path), self.assertRaisesRegex(cleanup.CleanupBlocked, 'route_not_allowed'):
                cleanup.mes_sender(path, {})


def transport_response(payload=None, *, status=200, content=None):
    if content is None:
        content = json.dumps(payload if payload is not None else {'code': 200, 'data': {}}).encode()
    return SimpleNamespace(status_code=status, content=content, history=[])


@contextmanager
def synthetic_transport(side_effect):
    fake = ModuleType('inventory.mes')
    fake.MES_BASE_URL, fake.MES_ROUTE_BASE = 'https://synthetic.invalid', '/route'
    fake.get_app_access_token = Mock(return_value='synthetic-token')
    with patch.dict(sys.modules, {'inventory.mes': fake}), patch('requests.post', side_effect=side_effect) as post, \
            patch.object(cleanup, 'MES_CALL_INTERVAL_SECONDS', 0), patch.object(cleanup, 'sleep') as sleep:
        yield post, sleep


class RetryTransportTests(unittest.TestCase):
    def failures(self):
        return [
            ('connect_timeout', requests.ConnectTimeout('synthetic-token https://private.invalid')),
            ('timeout', requests.Timeout('synthetic-token https://private.invalid')),
            ('connection', requests.ConnectionError('synthetic-token https://private.invalid')),
            ('http_429', transport_response(status=429)),
            ('http_502', transport_response(status=502)),
            ('code_500', transport_response({'code': 500, 'message': 'synthetic-token https://private.invalid'})),
            ('json_parse', transport_response(content=b'{synthetic-token https://private.invalid')),
        ]

    def test_each_read_route_recovers_from_retryable_failures_with_one_then_three_second_backoff(self):
        success = {'code': 200, 'data': {'synthetic': True}}
        for path in (cleanup.TASK_LIST, cleanup.TASK_DETAIL, cleanup.BASE_DETAIL):
            for kind, failure in self.failures():
                with self.subTest(path=path, kind=kind), synthetic_transport([failure, failure, transport_response(success)]) as (post, sleep):
                    self.assertEqual(cleanup.mes_sender(path, {'synthetic': 'read-only'}), success)
                    self.assertEqual(post.call_count, 3)
                    self.assertEqual(sleep.call_args_list, [call(0), call(1), call(0), call(3), call(0)])
                    self.assertTrue(all(invocation.kwargs['allow_redirects'] is False for invocation in post.call_args_list))
                    self.assertTrue(all(invocation.kwargs['timeout'] == (15, 30) for invocation in post.call_args_list))

    def test_retry_exhaustion_has_bounded_attempts_and_safe_phase_specific_errors(self):
        for path, phase in ((cleanup.TASK_LIST, 'task_list'), (cleanup.TASK_DETAIL, 'task_detail'),
                            (cleanup.BASE_DETAIL, 'base_detail')):
            for kind, failure in self.failures():
                with self.subTest(path=path, kind=kind), synthetic_transport([failure] * 3) as (post, sleep):
                    with self.assertRaises(cleanup.CleanupBlocked) as error:
                        cleanup.mes_sender(path, {})
                    self.assertEqual(str(error.exception), f'mes_result_unavailable:{phase}:{kind}')
                    self.assertEqual(post.call_count, 3)
                    self.assertEqual(sleep.call_args_list, [call(0), call(1), call(0), call(3), call(0)])

    def test_nonretryable_http_and_unexpected_errors_stop_after_one_read_attempt(self):
        for failure, kind in ((transport_response(status=403), 'http_403'),
                              (RuntimeError('synthetic-token https://private.invalid'), 'unexpected')):
            with self.subTest(kind=kind), synthetic_transport([failure]) as (post, sleep):
                with self.assertRaises(cleanup.CleanupBlocked) as error:
                    cleanup.mes_sender(cleanup.BASE_DETAIL, {})
                self.assertEqual(str(error.exception), f'mes_result_unavailable:base_detail:{kind}')
                post.assert_called_once()
                self.assertEqual(sleep.call_args_list, [call(0)])

    def test_permission_denial_is_fixed_and_never_retried_for_any_read_or_close(self):
        denied = transport_response({'code': 3500060, 'subCode': 'OPENAPI-DOMAIN/URL_NO_PERMISSION',
                                     'message': 'synthetic-token https://private.invalid 无权限调用该api'})
        for path, phase in ((cleanup.TASK_LIST, 'task_list'), (cleanup.TASK_DETAIL, 'task_detail'),
                            (cleanup.BASE_DETAIL, 'base_detail'), (cleanup.CLOSE, 'close')):
            with self.subTest(phase=phase), synthetic_transport([denied]) as (post, sleep):
                with self.assertRaises(cleanup.CleanupBlocked) as error:
                    cleanup.mes_sender(path, {})
                self.assertEqual(str(error.exception), f'mes_result_unavailable:{phase}:no_permission')
                post.assert_called_once()
                self.assertEqual(sleep.call_args_list, [call(0)])
                self.assertEqual(post.call_args.kwargs['timeout'], (15, 60) if phase == 'close' else (15, 30))

    def test_close_never_retries_timeout_connection_http_json_or_rejection(self):
        for kind, failure in self.failures() + [('unexpected', RuntimeError('synthetic-token'))]:
            with self.subTest(kind=kind), synthetic_transport([failure]) as (post, sleep):
                with self.assertRaises(cleanup.CleanupBlocked) as error:
                    cleanup.mes_sender(cleanup.CLOSE, {'workOrderCodeList': ['GD-1']})
                self.assertEqual(str(error.exception), f'mes_result_unavailable:close:{kind}')
                post.assert_called_once()
                self.assertEqual(post.call_args.kwargs['timeout'], (15, 60))
                self.assertEqual(sleep.call_args_list, [call(0)])

    def test_finish_cancel_resume_never_retry_any_transport_or_permission_failure(self):
        for path, phase in ((cleanup.FINISH, 'finish'), (cleanup.CANCEL, 'cancel'), (cleanup.RESUME, 'resume')):
            for kind, failure in self.failures() + [('no_permission', transport_response({'code': 3500060}))]:
                with self.subTest(phase=phase, kind=kind), synthetic_transport([failure]) as (post, sleep):
                    with self.assertRaises(cleanup.CleanupBlocked) as error:
                        cleanup.mes_sender(path, {'taskId': 1})
                    self.assertEqual(str(error.exception), f'mes_result_unavailable:{phase}:{kind}')
                    post.assert_called_once()
                    self.assertEqual(sleep.call_args_list, [call(0)])

    def test_successful_calls_are_spaced_before_each_dispatch(self):
        self.assertEqual(cleanup.MES_CALL_INTERVAL_SECONDS, 0.15)
        events = []
        def post(*args, **kwargs):
            events.append('post')
            return transport_response()
        with synthetic_transport(post) as (_, sleep):
            sleep.side_effect = lambda seconds: events.append(('sleep', seconds))
            cleanup.mes_sender(cleanup.TASK_DETAIL, {})
            cleanup.mes_sender(cleanup.CLOSE, {})
        self.assertEqual(events, [('sleep', 0), 'post', ('sleep', 0), 'post'])

    def test_task_list_does_not_erase_exhausted_transport_reason(self):
        with synthetic_transport([requests.Timeout('synthetic-token')] * 3) as (post, _):
            with self.assertRaisesRegex(cleanup.CleanupBlocked, '^mes_result_unavailable:task_list:timeout$'):
                cleanup.read_tasks(cleanup.mes_sender)
        self.assertEqual(post.call_count, 3)


class ApplyRetryIntegrationTests(ScopeTestCase):
    def setUp(self):
        self.mes = self.mes_fixture()
        with patch('sys.stderr', new=io.StringIO()):
            self.snapshot = cleanup.discover(self.mes)
        self.attempts = []

    def response(self, url, **kwargs):
        path = url.removeprefix('https://synthetic.invalid/route')
        body = kwargs['json']
        self.attempts.append((path, copy.deepcopy(body)))
        return transport_response(self.mes(path, body))

    def apply(self):
        events = []
        result = cleanup.apply_cleanup(cleanup.mes_sender, self.snapshot, self.snapshot['digest'], events.append)
        return result, events

    def test_preflight_and_postwrite_readback_retry_without_repeating_close(self):
        counts = {'preflight': 0, 'readback': 0}
        def post(url, **kwargs):
            path = url.removeprefix('https://synthetic.invalid/route')
            phase = ('preflight' if path == cleanup.BASE_DETAIL and not self.mes.writes()
                     else 'readback' if path == cleanup.TASK_DETAIL and self.mes.writes() else None)
            if phase and counts[phase] < 2:
                counts[phase] += 1
                raise requests.Timeout('synthetic-token')
            return self.response(url, **kwargs)
        with synthetic_transport(post) as (_, sleep):
            result, _ = self.apply()
        self.assertEqual(counts, {'preflight': 2, 'readback': 2})
        self.assertEqual(result['counts'], {'confirmed': 82})
        self.assertEqual(len(self.mes.writes()), 3)
        self.assertEqual([entry.args[0] for entry in sleep.call_args_list if entry.args[0]], [1, 3, 1, 3])
        self.assertEqual(result['digest'], self.snapshot['digest'])

    def test_task_write_rejection_from_transport_preserves_safe_provider_fields(self):
        denied = {'code': 400, 'subCode': 'SYNTHETIC_STATE_BLOCK',
                  'message': '暂停任务无法完工 access_token=PRIVATE https://private.invalid'}
        def post(url, **kwargs):
            if url.endswith(cleanup.FINISH) and kwargs['json']['taskId'] == 1:
                return transport_response(denied)
            return self.response(url, **kwargs)
        with synthetic_transport(post) as (sender, _):
            result, events = self.apply()
        first = result['task_results'][0]
        self.assertEqual((first['outcome'], first['reason'], first['mes_code']), ('rejected', 'mes_rejected', 400))
        self.assertEqual(first['mes_sub_code'], 'SYNTHETIC_STATE_BLOCK')
        self.assertIn('暂停任务无法完工', first['mes_message'])
        attempts = [row for row in sender.call_args_list if row.args[0].endswith(cleanup.FINISH)
                    and row.kwargs['json']['taskId'] == 1]
        self.assertEqual(len(attempts), 1)
        self.assertEqual(result['task_counts'], {'rejected': 1, 'confirmed': 163})
        self.assertNotIn('PRIVATE', json.dumps([result, events]))
        self.assertNotIn('private.invalid', json.dumps([result, events]))

    def test_transport_non200_weak_confirmation_stays_rejected_after_changed_or_failed_readback(self):
        for readback in ('final', 'unavailable'):
            with self.subTest(readback=readback):
                self.mes = self.mes_fixture(1, 1)
                snapshot = cleanup.discover(self.mes, force_finish=True)
                sent = False
                def post(url, **kwargs):
                    nonlocal sent
                    if url.endswith(cleanup.FINISH):
                        sent = True
                        if readback == 'final':
                            self.mes.tasks[0]['taskStatus']['code'] = 4
                        return transport_response({'code': 1500159, 'needCheck': 1,
                            'subCode': 'WEAK_MATERIAL_CHECK', 'message': '存在必投物料未投料'})
                    if url.endswith(cleanup.TASK_DETAIL) and sent and readback == 'unavailable':
                        raise requests.Timeout('synthetic-private-timeout')
                    return self.response(url, **kwargs)
                with synthetic_transport(post) as (sender, _):
                    result = cleanup.apply_cleanup(cleanup.mes_sender, snapshot, snapshot['digest'],
                                                   lambda _: None, force_finish=True, max_tasks=1)
                task = result['task_results'][0]
                self.assertEqual((task['outcome'], task['reason'], task['mes_code']),
                                 ('rejected', 'mes_confirmation_required', 1500159))
                self.assertEqual(task['mes_need_check'], 1)
                self.assertEqual(task['mes_sub_code'], 'WEAK_MATERIAL_CHECK')
                self.assertEqual(task['mes_message'], '存在必投物料未投料')
                attempts = [call for call in sender.call_args_list if call.args[0].endswith(cleanup.FINISH)]
                self.assertEqual(len(attempts), 1)
                self.assertIs(attempts[0].kwargs['json']['forceFinish'], True)
                self.assertEqual(result['task_counts'], {'rejected': 1})
                if readback == 'final':
                    self.assertEqual(task['readback']['status'], 4)
                else:
                    self.assertEqual(task['readback_error'], 'mes_result_unavailable:task_detail:timeout')
                self.assertNotIn('synthetic-private-timeout', json.dumps(result))

    def test_exhausted_preflight_stops_before_close_and_preserves_reason(self):
        count = 0
        def post(url, **kwargs):
            nonlocal count
            if url.endswith(cleanup.TASK_LIST):
                count += 1
                raise requests.Timeout('synthetic-token')
            return self.response(url, **kwargs)
        with synthetic_transport(post):
            result, events = self.apply()
        self.assertEqual(count, 3 * (1 + len(self.snapshot['orders'])))
        self.assertFalse(self.mes.writes())
        self.assertFalse(self.mes.task_writes())
        self.assertEqual(result['counts'], {'blocked': 82})
        self.assertEqual(result['task_counts'], {'blocked': 30, 'not_sent': 134})
        self.assertEqual(result['task_results'][0]['reason'], 'mes_result_unavailable:task_list:timeout')
        self.assertFalse(any(event['event'] == 'batch_sending' for event in events))
        self.assertNotIn('synthetic-token', json.dumps([result, events]))

    def test_exhausted_readback_stays_uncertain_and_prevents_later_batches(self):
        count = 0
        def post(url, **kwargs):
            nonlocal count
            if url.endswith(cleanup.TASK_DETAIL) and self.mes.writes() and kwargs['json']['taskId'] == 1:
                count += 1
                raise requests.ConnectionError('synthetic-token')
            return self.response(url, **kwargs)
        with synthetic_transport(post):
            result, events = self.apply()
        self.assertEqual(count, 3)
        self.assertEqual(len(self.mes.writes()), 1)
        self.assertEqual(result['counts'], {'uncertain': 1, 'confirmed': 29, 'not_sent': 52})
        self.assertEqual(result['results'][0]['reason'], 'mes_result_unavailable:task_detail:connection')
        self.assertNotIn('synthetic-token', json.dumps([result, events]))

    def test_close_connect_timeout_marks_batch_not_sent_without_retry_or_readback(self):
        routes = []
        def post(url, **kwargs):
            path = url.removeprefix('https://synthetic.invalid/route')
            routes.append(path)
            if path == cleanup.CLOSE:
                raise requests.ConnectTimeout('synthetic-token https://private.invalid')
            return self.response(url, **kwargs)
        with synthetic_transport(post) as (_, sleep):
            result, events = self.apply()
        self.assertEqual(routes.count(cleanup.CLOSE), 1)
        self.assertEqual(routes[-1], cleanup.CLOSE)
        self.assertFalse(self.mes.writes())
        self.assertEqual(result['counts'], {'not_sent': 82})
        self.assertEqual(result['reverse_candidates'], [])
        recorded = [event for event in events if event['event'] == 'order_result']
        self.assertEqual(len(recorded), 30)
        self.assertTrue(all(row['outcome'] == 'not_sent' and
                            row['reason'] == 'mes_result_unavailable:close:connect_timeout' for row in recorded))
        self.assertTrue(all(entry.args == (0,) for entry in sleep.call_args_list))
        self.assertNotIn('synthetic-token', json.dumps([result, events]))

    def test_close_lost_response_can_confirm_only_by_final_readback_without_repeating_targets(self):
        for exception, kind in ((requests.ReadTimeout, 'timeout'), (requests.ConnectionError, 'connection')):
            with self.subTest(exception=exception.__name__):
                self.mes = self.mes_fixture()
                routes = []
                def post(url, **kwargs):
                    path = url.removeprefix('https://synthetic.invalid/route')
                    routes.append(path)
                    if path == cleanup.CLOSE:
                        # The server accepted the write, but its response was lost.
                        self.mes(path, kwargs['json'])
                        raise exception('synthetic-token https://private.invalid')
                    return self.response(url, **kwargs)
                with synthetic_transport(post):
                    result, events = self.apply()
                self.assertEqual(routes.count(cleanup.CLOSE), 3)
                after_close = routes[routes.index(cleanup.CLOSE) + 1:]
                self.assertIn(cleanup.BASE_DETAIL, after_close)
                self.assertIn(cleanup.TASK_DETAIL, after_close)
                self.assertEqual(result['counts'], {'confirmed': 82})
                self.assertEqual(result['results'][0]['reason'], f'mes_result_unavailable:close:{kind}')
                self.assertEqual(result['results'][0]['readback']['status'], 5)
                self.assertEqual(len(self.mes.writes()), 3)
                codes = [code for body in self.mes.writes() for code in body['workOrderCodeList']]
                self.assertEqual(len(codes), len(set(codes)))
                self.assertNotIn('synthetic-token', json.dumps([result, events]))
