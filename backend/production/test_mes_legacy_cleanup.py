"""Synthetic-only cleanup contracts: no settings, database or MES connection."""
import copy
import io
import json
import sys
import unittest
from datetime import datetime
from types import ModuleType
from unittest.mock import Mock, patch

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
        self.closed_task_status = 5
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
                'processCode': 'ZS', 'taskStatus': {'code': (number % 3) + 1},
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
                'relatedWorkOrderCode': row['workOrderCode'], 'processCode': row['processCode'],
                'taskStatus': {'code': self.task_detail_status.get(row['taskId'], row['taskStatus']['code'])},
                'workOrderMainOutputMaterial': {'code': row['progressReportOpenVO']['materialInfo']['baseInfo']['code']},
            }}
        if path == cleanup.CLOSE:
            if self.write_exception:
                raise self.write_exception
            codes = body['workOrderCodeList']
            if self.lag_task_list and self.list_snapshot is None:
                self.list_snapshot = copy.deepcopy(self.tasks)
            for code in codes:
                if code not in self.fail:
                    self.orders[code]['status']['code'] = 5
                    for row in self.tasks:
                        if row['workOrderCode'] == code and row['taskStatus']['code'] in (1, 2, 3):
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


class DiscoveryTests(unittest.TestCase):
    def test_read_only_manifest_groups_tasks_and_preserves_exact_quantities(self):
        mes = SyntheticMes()
        snapshot = cleanup.discover(mes)
        self.assertEqual((snapshot['task_count'], snapshot['order_count']), (164, 82))
        self.assertTrue(snapshot['apply_allowed'])
        self.assertEqual(mes.writes(), [])
        self.assertEqual(snapshot['orders'][0]['tasks'][0]['reported_quantity'], '12.340')
        self.assertEqual(snapshot['reverse_close_path'], cleanup.REVERSE_CLOSE)
        self.assertEqual(snapshot['digest'], cleanup.digest(snapshot['orders']))

    def test_only_exact_zs_and_non_wj_orders_are_candidates(self):
        mes = SyntheticMes(154, 1)
        for number, process in ((0, 'JG'), (1, 'zs'), (2, 'ZS-other')):
            mes.tasks[number]['processCode'] = process
        order = mes.orders.pop('GD-0004')
        order['code'] = 'WJ-ZS-20260801-1-1'
        mes.orders[order['code']] = order
        mes.tasks[3]['workOrderCode'] = order['code']
        result = cleanup.discover(mes)
        self.assertEqual(result['task_count'], 150)
        self.assertTrue(result['apply_allowed'])
        queried = [body['workOrderCode'] for path, body in mes.calls if path == cleanup.BASE_DETAIL]
        self.assertNotIn(order['code'], queried)
        self.assertNotIn('GD-0001', queried)

    def test_count_gate_uses_tasks_and_includes_both_boundaries(self):
        for count, allowed in ((149, False), (150, True), (180, True), (181, False)):
            with self.subTest(count=count):
                result = cleanup.discover(SyntheticMes(count))
                self.assertEqual(result['task_count'], count)
                self.assertEqual(result['apply_allowed'], allowed)

    def test_cutoff_is_exclusive_in_shanghai_and_new_creation_cannot_hide_behind_old_plan(self):
        for key in ('createdAt', 'plannedStartTime'):
            with self.subTest(key=key):
                mes = SyntheticMes(151, 1)
                mes.orders['GD-0001'][key] = epoch('2026-09-01')
                result = cleanup.discover(mes)
                self.assertEqual(result['task_count'], 150)
                self.assertEqual(result['excluded'][0]['work_order_code'], 'GD-0001')
                self.assertTrue(result['apply_allowed'])

    def test_one_known_old_date_is_enough_but_two_missing_dates_block(self):
        for key in ('createdAt', 'plannedStartTime'):
            mes = SyntheticMes(150)
            mes.orders['GD-0001'][key] = None
            self.assertTrue(cleanup.discover(mes)['apply_allowed'])
        mes.orders['GD-0001']['createdAt'] = None
        mes.orders['GD-0001']['plannedStartTime'] = None
        with self.assertRaisesRegex(cleanup.CleanupBlocked, 'missing_order_date'):
            cleanup.discover(mes)

    def test_invalid_dates_are_not_treated_as_missing_fallback(self):
        for value in (True, 0, -1, '2026-08-01', '1785513600000'):
            mes = SyntheticMes()
            mes.orders['GD-0001']['createdAt'] = value
            with self.subTest(value=value), self.assertRaisesRegex(cleanup.CleanupBlocked, 'invalid_order_date'):
                cleanup.discover(mes)

    def test_other_open_process_on_same_order_blocks_whole_apply(self):
        mes = SyntheticMes()
        mes.tasks[0]['processCode'] = 'JG'
        result = cleanup.discover(mes)
        self.assertFalse(result['apply_allowed'])
        self.assertIn({'work_order_code': 'GD-0001', 'reason': 'other_open_process'}, result['blockers'])
        self.assertNotIn('GD-0001', [row['work_order_code'] for row in result['orders']])

    def test_closed_sibling_is_retained_without_inflating_open_task_count(self):
        mes = SyntheticMes(165)
        mes.tasks[0]['processCode'] = 'JG'
        mes.tasks[0]['taskStatus']['code'] = 5
        result = cleanup.discover(mes)
        self.assertEqual(result['task_count'], 164)
        self.assertTrue(result['apply_allowed'])
        self.assertEqual(len(result['orders'][0]['tasks']), 2)

    def test_draft_or_already_closed_parent_blocks(self):
        for value in (0, 5):
            mes = SyntheticMes()
            mes.orders['GD-0001']['status']['code'] = value
            result = cleanup.discover(mes)
            self.assertFalse(result['apply_allowed'])
            self.assertIn({'work_order_code': 'GD-0001', 'reason': 'order_not_open'}, result['blockers'])

    def test_task_snapshot_change_between_global_and_order_list_blocks(self):
        mes = SyntheticMes()

        def send(path, body):
            result = mes(path, body)
            if path == cleanup.TASK_LIST and 'workOrderIdList' in body:
                result['data']['list'][0]['taskStatus']['code'] = 1
            return result

        with self.assertRaisesRegex(cleanup.CleanupBlocked, 'task_snapshot_changed'):
            cleanup.discover(send)
        self.assertEqual(mes.writes(), [])

    def test_pagination_duplicate_partial_total_change_and_permission_failure_block(self):
        for failure in ('duplicate', 'partial', 'total_change', 'permission'):
            mes = SyntheticMes()

            def send(path, body):
                result = mes(path, body)
                if path == cleanup.TASK_LIST and 'taskStatusList' in body:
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

            with self.subTest(failure=failure), self.assertRaises(cleanup.CleanupBlocked) as error:
                cleanup.discover(send)
            self.assertNotIn('secret-synthetic-token', str(error.exception))
            self.assertEqual(mes.writes(), [])

    def test_unknown_status_and_order_identity_mismatch_block(self):
        for field, value in (('status', {'code': 99}), ('code', 'OTHER')):
            mes = SyntheticMes()
            mes.orders['GD-0001'][field] = value
            with self.subTest(field=field), self.assertRaises(cleanup.CleanupBlocked):
                cleanup.discover(mes)

    def test_task_status_zero_is_not_a_valid_inactive_sibling(self):
        mes = SyntheticMes(165)
        mes.tasks[0]['taskStatus']['code'] = 0
        with self.assertRaises(cleanup.CleanupBlocked):
            cleanup.discover(mes)
        self.assertEqual(mes.writes(), [])

    def test_reported_quantity_missing_stays_null_and_invalid_values_block(self):
        row = SyntheticMes(1).tasks[0]
        del row['progressReportOpenVO']['alreadyReportedAmount']
        self.assertIsNone(cleanup.task(row)['reported_quantity'])
        for amount in ('NaN', 'Infinity', '-1', 'bad', True):
            row['progressReportOpenVO']['alreadyReportedAmount'] = {'amount': amount}
            with self.subTest(amount=amount), self.assertRaises(cleanup.CleanupBlocked):
                cleanup.task(row)


class ApplyTests(unittest.TestCase):
    def run_apply(self, mes, snapshot=None):
        snapshot = snapshot or cleanup.discover(mes)
        events = []
        result = cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], events.append)
        return result, events

    def test_batches_are_unique_at_most_30_and_confirmed_by_order_and_task_readback(self):
        mes = SyntheticMes(164)
        result, events = self.run_apply(mes)
        self.assertEqual(result['counts'], {'confirmed': 82})
        self.assertEqual([len(body['workOrderCodeList']) for body in mes.writes()], [30, 30, 22])
        codes = [code for body in mes.writes() for code in body['workOrderCodeList']]
        self.assertEqual(len(set(codes)), 82)
        self.assertTrue(all(body['operateReason'] == cleanup.REASON for body in mes.writes()))
        self.assertEqual(len(result['reverse_candidates']), 82)
        self.assertTrue(all(row['status_before'] == 3 for row in result['reverse_candidates']))
        self.assertEqual(events[0]['event'], 'batch_sending')
        self.assertTrue(all(row['readback']['status'] == 5 for row in result['results']))

    def test_reviewed_digest_or_gate_mismatch_prevents_any_write(self):
        for count, expected in ((164, '0' * 64), (164, None), (149, 'correct')):
            mes = SyntheticMes(count)
            snapshot = cleanup.discover(mes)
            with self.subTest(count=count, expected=expected), self.assertRaises(cleanup.CleanupBlocked):
                cleanup.apply_cleanup(mes, snapshot, snapshot['digest'] if expected == 'correct' else expected, lambda _: None)
            self.assertEqual(mes.writes(), [])

    def test_preflight_status_report_quantity_or_new_sibling_change_stops_before_write(self):
        for change in ('status', 'quantity', 'new_sibling', 'date'):
            mes = SyntheticMes()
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
                self.assertEqual(result['counts'], {'blocked': 30, 'not_sent': 52})

    def test_partial_rejection_is_distinct_and_only_confirmed_orders_are_reverse_candidates(self):
        mes = SyntheticMes()
        mes.fail = {'GD-0001', 'GD-0040'}
        result, _ = self.run_apply(mes)
        self.assertEqual(result['counts'], {'rejected': 2, 'confirmed': 80})
        self.assertEqual(len(mes.writes()), 3)
        self.assertEqual(len(result['reverse_candidates']), 80)

    def test_timeout_is_not_retried_and_later_batches_are_not_sent(self):
        mes = SyntheticMes()
        mes.write_exception = TimeoutError('secret-synthetic-token')
        result, events = self.run_apply(mes)
        self.assertEqual(len(mes.writes()), 1)
        self.assertEqual(result['counts'], {'uncertain': 30, 'not_sent': 52})
        self.assertNotIn('secret-synthetic-token', json.dumps([result, events]))

    def test_success_http_or_incomplete_ack_is_not_proof_and_halts_later_batches(self):
        cases = [
            {'code': 200}, {'code': 200, 'data': {}},
            {'code': 200, 'data': {'failAmount': 1, 'failResults': []}},
            {'code': 200, 'data': {'failAmount': 1, 'failResults': [{'workOrderCode': 'FOREIGN'}]}},
            {'code': 200, 'needCheck': 1, 'data': {'failAmount': 0, 'failResults': []}},
        ]
        for payload in cases:
            mes = SyntheticMes()
            mes.ack_override = payload
            result, _ = self.run_apply(mes)
            with self.subTest(payload=payload):
                self.assertEqual(len(mes.writes()), 1)
                self.assertEqual(result['counts'], {'uncertain': 30, 'not_sent': 52})

    def test_closed_order_with_still_open_tasks_is_uncertain(self):
        mes = SyntheticMes()
        mes.closed_task_status = 2
        result, _ = self.run_apply(mes)
        self.assertEqual(result['counts'], {'uncertain': 30, 'not_sent': 52})
        self.assertEqual(len(mes.writes()), 1)

    def test_readback_identity_or_part_change_is_uncertain_not_confirmed(self):
        for changed in ('id', 'part', 'process', 'task_code'):
            mes = SyntheticMes()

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
        mes = SyntheticMes()
        mes.lag_task_list = True
        result, _ = self.run_apply(mes)
        self.assertEqual(result['counts'], {'confirmed': 82})
        self.assertEqual(len(mes.writes()), 3)
        self.assertEqual(mes.list_snapshot[0]['taskStatus']['code'], 2)
        self.assertEqual(mes.tasks[0]['taskStatus']['code'], 5)
        self.assertTrue(all(state['status'] == 5 for row in result['results']
                            for state in row['readback']['task_states']))
        # 2 global pages + 82 discovery order lists + 82 preflight order lists.
        # Post-write confirmation never adds a search-backed task-list request.
        self.assertEqual(sum(path == cleanup.TASK_LIST for path, _ in mes.calls), 166)

    def test_direct_task_status_preflight_blocks_when_search_list_is_stale(self):
        mes = SyntheticMes()
        snapshot = cleanup.discover(mes)
        mes.task_detail_status[1] = 4
        result, _ = self.run_apply(mes, snapshot)
        self.assertEqual(mes.writes(), [])
        self.assertEqual(result['counts'], {'blocked': 30, 'not_sent': 52})

    def test_direct_task_identity_must_match_even_when_list_matches(self):
        for field, value in (('taskId', 999), ('taskCode', 'OTHER'),
                             ('relatedWorkOrderId', 999), ('relatedWorkOrderCode', 'OTHER')):
            mes = SyntheticMes()
            snapshot = cleanup.discover(mes)

            def send(path, body):
                result = mes(path, body)
                if path == cleanup.TASK_DETAIL and body['taskId'] == 1:
                    result['data'][field] = value
                return result

            result = cleanup.apply_cleanup(send, snapshot, snapshot['digest'], lambda _: None)
            with self.subTest(field=field):
                self.assertEqual(mes.writes(), [])
                self.assertEqual(result['counts'], {'blocked': 30, 'not_sent': 52})

    def test_direct_readback_permission_failure_stops_without_retry_or_secret_output(self):
        mes = SyntheticMes()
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


class CommandTests(unittest.TestCase):
    def run_command(self, mes, *arguments):
        stream = io.StringIO()
        command = Command(stdout=stream, stderr=stream, no_color=True)
        options = vars(command.create_parser('manage.py', 'cleanup_legacy_injection_tasks').parse_args(arguments))
        with patch('production.management.commands.cleanup_legacy_injection_tasks.mes_sender', mes):
            command.handle(**options)
        return stream.getvalue()

    def test_default_and_explicit_dry_run_never_write_and_emit_audit_fields(self):
        for arguments in ((), ('--dry-run',)):
            mes = SyntheticMes()
            output = self.run_command(mes, *arguments)
            records = [json.loads(line) for line in output.splitlines()]
            self.assertEqual(records[0]['mode'], 'dry_run')
            self.assertEqual(records[0]['task_count'], 164)
            self.assertIn('created_at', records[1])
            self.assertIn('part_no', records[1]['tasks'][0])
            self.assertEqual(mes.writes(), [])

    def test_apply_without_digest_stops_before_any_read(self):
        mes = SyntheticMes()
        with self.assertRaisesRegex(CommandError, 'expected-digest'):
            self.run_command(mes, '--apply')
        self.assertEqual(mes.calls, [])

    def test_read_exception_message_is_not_exposed(self):
        secret = 'secret-synthetic-token'
        with self.assertRaises(CommandError) as error:
            self.run_command(Mock(side_effect=RuntimeError(secret)))
        self.assertNotIn(secret, str(error.exception))

    def test_partial_apply_returns_failure_without_retry(self):
        mes = SyntheticMes()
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
        with patch.dict(sys.modules, {'inventory.mes': fake}), patch('requests.post', side_effect=TimeoutError('synthetic-token')) as post:
            with self.assertRaisesRegex(cleanup.CleanupBlocked, '^mes_result_unavailable$'):
                cleanup.mes_sender(cleanup.CLOSE, {'workOrderCodeList': ['GD-1'], 'operateReason': cleanup.REASON})
        post.assert_called_once()
        fake.get_app_access_token.assert_called_once()
        fake.get_access_token.assert_not_called()
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertEqual(post.call_args.kwargs['timeout'], (3, 15))
        self.assertNotIn('synthetic-token', post.call_args.args[0])

    def test_create_start_reverse_and_unrelated_routes_are_never_exposed(self):
        for path in ('/med/open/v2/work_order/_doimport', '/mfg/open/v2/produce_task/_start', cleanup.REVERSE_CLOSE):
            with self.subTest(path=path), self.assertRaisesRegex(cleanup.CleanupBlocked, 'route_not_allowed'):
                cleanup.mes_sender(path, {})
