"""Synthetic coverage for the criterion-scoped cleanup. No live MES access."""

import copy
import io
import json
from collections import Counter
from unittest import TestCase
from unittest.mock import patch

import requests
from django.core.management.base import CommandError

from . import mes_legacy_cleanup as legacy
from . import mes_legacy_cleanup_pre_sept as cleanup
from .test_mes_legacy_cleanup import SyntheticMes, epoch


class CriterionMes(SyntheticMes):
    def __init__(self, count):
        super().__init__(count, tasks_per_order=1)
        self.list_overrides = {}
        self.reverse_order_list = False
        for order in self.orders.values():
            order['updatedAt'] = epoch('2026-08-28')

    def __call__(self, path, body):
        if path != cleanup.BASE_LIST:
            return super().__call__(path, body)
        self.calls.append((path, copy.deepcopy(body)))
        # The list filters status only. The command must check dates locally.
        items = sorted(self.orders.items(), reverse=self.reverse_order_list)
        rows = [{
            'workOrderCode': code,
            'workOrderId': order['id'],
            'workOrderStatus': order['status'],
            'createdAt': order.get('createdAt'),
            'plannedStartTime': order.get('plannedStartTime'),
            'updatedAt': order.get('updatedAt'),
        } for code, order in items if order['status']['code'] in body['workOrderStatusList']]
        start = (body['page'] - 1) * body['size']
        result = {'list': rows[start:start + body['size']], 'total': len(rows)}
        return {'code': 200, 'data': {**result, **self.list_overrides.get(body['page'], {})}}

    def clear_tasks(self, *ids):
        self.tasks = [row for row in self.tasks if row['taskId'] not in ids]

    def closed_codes(self):
        return [code for body in self.writes() for code in body['workOrderCodeList']]


class CriterionCleanupTests(TestCase):
    def setUp(self):
        fixture = patch.object(legacy, 'load_scope', return_value=[])
        self.scope = fixture.start()
        self.addCleanup(fixture.stop)
        stderr = patch('sys.stderr', new=io.StringIO())
        self.progress = stderr.start()
        self.addCleanup(stderr.stop)

    def allow_small_scope(self):
        limit = patch.object(cleanup, 'MIN_ORDERS', 1)
        limit.start()
        self.addCleanup(limit.stop)

    def apply(self, mes, snapshot=None, **options):
        discovery_options = {key: value for key, value in options.items()
                             if key in {'force_finish', 'include_recent'}}
        if snapshot is None:
            snapshot = cleanup.discover(mes, **discovery_options)
        return cleanup.apply_cleanup(mes, snapshot, snapshot['digest'], lambda _: None, **options)

    def run_command(self, mes, *args):
        from .management.commands import cleanup_legacy_orders_pre_sept as cli

        stream = io.StringIO()
        command = cli.Command(stdout=stream, stderr=stream, no_color=True)
        parser = command.create_parser('manage.py', 'cleanup_legacy_orders_pre_sept')
        with patch.object(cli, 'mes_sender', mes):
            command.handle(**vars(parser.parse_args(args)))
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    def test_scope_excludes_boundary_wj_fixture_missing_creation_and_recent_activity(self):
        self.allow_small_scope()
        mes = CriterionMes(6)
        mes.tasks.clear()
        mes.orders['GD-0001']['createdAt'] = epoch('2026-09-01') - 1
        mes.orders['GD-0001']['plannedStartTime'] = epoch('2026-09-02')
        mes.orders['GD-0002']['createdAt'] = epoch('2026-09-01')
        mes.orders['WJ-TEST'] = mes.orders.pop('GD-0003')
        mes.orders['WJ-TEST']['code'] = 'WJ-TEST'
        del mes.orders['GD-0004']['createdAt']
        self.scope.return_value = [{'work_order_code': 'GD-0005', 'work_order_id': '5'}]
        mes.orders['GD-0006']['updatedAt'] = epoch('2026-11-06') + 1

        snapshot = cleanup.discover(mes)
        self.assertTrue(snapshot['apply_allowed'])
        self.assertEqual([row['work_order_code'] for row in snapshot['orders']], ['GD-0001'])
        self.assertTrue(snapshot['orders'][0]['close_eligible'])
        self.assertEqual([body for path, body in mes.calls if path == cleanup.BASE_LIST], [{
            'workOrderStatusList': [0, 1, 2, 3, 4],
            'page': 1, 'size': 20,
        }])
        self.assertEqual([body['workOrderIdList'] for path, body in mes.calls if path == legacy.TASK_LIST], [[1]])
        reasons = {row['work_order_code']: row['reason'] for row in snapshot['excluded']}
        self.assertEqual(reasons['GD-0002'], 'created_after_cutoff')
        self.assertEqual(reasons['GD-0006'], 'recent_activity')
        self.assertFalse(mes.task_writes() or mes.writes())

        allowed = cleanup.discover(mes, include_recent=True)
        self.assertEqual({row['work_order_code'] for row in allowed['orders']}, {'GD-0001', 'GD-0006'})
        self.assertNotEqual(snapshot['digest'], allowed['digest'])

    def test_full_open_list_can_exceed_gate_when_local_candidates_are_within_gate(self):
        mes = CriterionMes(720)
        mes.tasks.clear()
        for number in range(641, 721):
            mes.orders[f'GD-{number:04}']['createdAt'] = epoch('2026-09-01') + number
        snapshot = cleanup.discover(mes)
        self.assertTrue(snapshot['apply_allowed'])
        self.assertEqual((snapshot['listed_count'], snapshot['candidate_count']), (720, 640))
        self.assertEqual(Counter(row['reason'] for row in snapshot['excluded']), {'created_after_cutoff': 80})
        pages = [body for path, body in mes.calls if path == cleanup.BASE_LIST]
        self.assertEqual(len(pages), 36)
        self.assertTrue(all(set(body) == {'workOrderStatusList', 'page', 'size'} for body in pages))
        self.assertFalse(mes.task_writes() or mes.writes())

    def test_pagination_total_drift_short_page_and_repeated_identity_block_all_writes(self):
        self.allow_small_scope()
        for override in ({2: {'total': 22}}, {2: {'list': []}}, {1: {'total': 19}},
                         {2: {'list': [{'workOrderCode': 'GD-0001', 'workOrderId': 1}]}}):
            with self.subTest(override=override):
                mes = CriterionMes(21)
                mes.list_overrides = override
                try:
                    snapshot = cleanup.discover(mes)
                except legacy.CleanupBlocked:
                    pass
                else:
                    self.assertFalse(snapshot['apply_allowed'])
                    with self.assertRaises(legacy.CleanupBlocked):
                        self.apply(mes, snapshot)
                self.assertFalse(mes.task_writes() or mes.writes())

    def test_real_population_gate_and_fifty_order_progress(self):
        for count, allowed in ((599, False), (600, True), (700, True), (701, False)):
            with self.subTest(count=count):
                mes = CriterionMes(count)
                mes.tasks.clear()
                snapshot = cleanup.discover(mes)
                self.assertEqual(snapshot['apply_allowed'], allowed)
                self.assertFalse(mes.task_writes() or mes.writes())
        self.assertTrue(any(json.loads(line).get('processed') == 50
                            for line in self.progress.getvalue().splitlines()))

    def test_digest_is_stable_across_list_order_but_changes_with_tasks_and_force(self):
        self.allow_small_scope()
        mes = CriterionMes(21)
        snapshot = cleanup.discover(mes)
        mes.reverse_order_list = True
        self.assertEqual(cleanup.discover(mes)['digest'], snapshot['digest'])
        forced = cleanup.discover(mes, force_finish=True)
        self.assertNotEqual(forced['digest'], snapshot['digest'])
        with self.assertRaises(legacy.CleanupBlocked):
            self.apply(mes, forced)
        mes.tasks[0]['taskStatus']['code'] = 3
        self.assertNotEqual(cleanup.discover(mes)['digest'], snapshot['digest'])
        self.assertFalse(mes.task_writes() or mes.writes())

    def test_empty_and_final_orders_close_in_batches_without_task_details(self):
        self.allow_small_scope()
        mes = CriterionMes(32)
        mes.tasks = mes.tasks[:1]
        mes.tasks[0]['taskStatus']['code'] = 4
        mes.orders['GD-0032']['status']['code'] = 0
        # An explicit zero total is a valid empty-task order.
        result = self.apply(mes)
        self.assertEqual(result['counts'], {'confirmed': 32})
        self.assertEqual([len(batch['workOrderCodeList']) for batch in mes.writes()], [30, 2])
        self.assertEqual(len(set(mes.closed_codes())), 32)
        self.assertEqual({row['work_order_code'] for row in result['reverse_candidates']}, set(mes.closed_codes()))
        self.assertFalse(mes.task_writes())
        self.assertFalse(any(path == legacy.TASK_DETAIL for path, _ in mes.calls))
        task_list_reads = Counter(tuple(body['workOrderIdList']) for path, body in mes.calls
                                  if path == legacy.TASK_LIST)
        self.assertEqual(len(task_list_reads), 32)
        self.assertEqual(set(task_list_reads.values()), {1})

    def test_state_rules_handle_jg_and_only_finish_uses_force(self):
        self.allow_small_scope()
        for force in (False, True):
            with self.subTest(force=force):
                mes = CriterionMes(5)
                for row, state in zip(mes.tasks, (1, 2, 3, 4, 5)):
                    row['taskStatus']['code'] = state
                    row['processCode'] = 'JG'
                result = self.apply(mes, force_finish=force)
                self.assertEqual(result['task_counts'], {'confirmed': 3, 'already_final': 2})
                self.assertEqual(result['counts'], {'confirmed': 5})
                self.assertEqual([(path, body['taskId']) for path, body in mes.task_writes()], [
                    (legacy.CANCEL, 1), (legacy.FINISH, 2), (legacy.RESUME, 3), (legacy.FINISH, 3),
                ])
                for path, body in mes.task_writes():
                    if path == legacy.FINISH:
                        self.assertIs(body['forceFinish'], force)
                    else:
                        self.assertNotIn('forceFinish', body)
                    self.assertNotIn('skipWeakControlRule', body)
                    self.assertNotIn('operatorId', body)
                resume_index = next(i for i, (path, _) in enumerate(mes.calls) if path == legacy.RESUME)
                self.assertEqual(mes.calls[resume_index + 1], (legacy.TASK_DETAIL, {'taskId': 3}))
                self.assertEqual(result['process_counts'], {'JG': 5})

    def test_direct_process_drift_prevents_task_mutation_and_allows_other_final_close(self):
        self.allow_small_scope()
        mes = CriterionMes(2)
        mes.clear_tasks(2)
        mes.tasks[0]['processCode'] = 'JG'
        snapshot = cleanup.discover(mes)

        def changed_detail(path, body):
            response = mes(path, body)
            if path == legacy.TASK_DETAIL:
                response['data']['relatedProcessCode'] = 'ZS'
            return response

        result = self.apply(changed_detail, snapshot)
        self.assertEqual(result['task_counts'], {'blocked': 1})
        self.assertEqual(result['task_results'][0]['reason'], 'task_process_changed')
        self.assertFalse(mes.task_writes())
        self.assertEqual(mes.closed_codes(), ['GD-0002'])

    def test_task_and_close_limits_are_independent_and_mark_not_attempted(self):
        self.allow_small_scope()
        mes = CriterionMes(5)
        mes.clear_tasks(1, 4, 5)
        result = self.apply(mes, force_finish=True, max_tasks=1, max_close=2)
        self.assertEqual([body['taskId'] for _, body in mes.task_writes()], [2])
        self.assertEqual(result['task_counts'], {'confirmed': 1, 'not_attempted': 1})
        self.assertEqual(mes.closed_codes(), ['GD-0001', 'GD-0002'])
        orders = {row['work_order_code']: row['outcome'] for row in result['results']}
        self.assertEqual(orders['GD-0004'], 'not_attempted')
        self.assertEqual(orders['GD-0005'], 'not_attempted')
        self.assertNotIn('GD-0003', mes.closed_codes())

    def test_command_rebuilds_reviewed_forced_manifest_before_bounded_writes(self):
        self.allow_small_scope()
        mes = CriterionMes(3)
        mes.clear_tasks(1, 3)
        reviewed = self.run_command(mes, '--dry-run', '--force-finish')[0]
        self.assertTrue(reviewed['apply_allowed'])
        self.assertFalse(mes.task_writes() or mes.writes())
        with self.assertRaises(CommandError):
            self.run_command(mes, '--apply', '--expected-digest', reviewed['digest'])
        self.assertFalse(mes.task_writes() or mes.writes())
        output = self.run_command(mes, '--apply', '--force-finish', '--max-tasks', '1',
                                  '--max-close', '1', '--expected-digest', reviewed['digest'])
        self.assertEqual(output[-1]['task_counts'], {'confirmed': 1})
        self.assertEqual(output[-1]['counts'], {'confirmed': 1, 'not_attempted': 2})
        self.assertEqual(mes.closed_codes(), ['GD-0001'])
        self.assertIs(mes.task_writes()[0][1]['forceFinish'], True)

    def test_consecutive_rejections_stop_tasks_but_close_an_empty_order(self):
        self.allow_small_scope()
        mes = CriterionMes(13)
        mes.clear_tasks(13)
        mes.task_ack_override = {'code': 1500159, 'message': '存在必投物料未投料'}
        result = self.apply(mes, force_finish=True)
        self.assertEqual(result['stop_reason'], 'consecutive_rejections')
        self.assertEqual(result['task_counts'], {'rejected': 10, 'not_sent': 2})
        self.assertEqual(len(mes.task_writes()), 10)
        self.assertEqual(mes.closed_codes(), ['GD-0013'])

    def test_uncertain_or_not_sent_task_stops_task_stage_and_allows_final_close(self):
        self.allow_small_scope()
        failures = ((requests.ReadTimeout('synthetic-private-timeout'), 'uncertain'),
                    (legacy.CleanupConnectTimeout('mes_result_unavailable:finish:connect_timeout'), 'not_sent'))
        for error, outcome in failures:
            with self.subTest(outcome=outcome):
                mes = CriterionMes(3)
                mes.clear_tasks(3)
                mes.task_write_exception = error
                result = self.apply(mes)
                self.assertEqual([row['outcome'] for row in result['task_results']], [outcome, 'not_sent'])
                self.assertEqual([body['taskId'] for _, body in mes.task_writes()], [1])
                self.assertEqual(mes.closed_codes(), ['GD-0003'])

    def test_weak_confirmation_and_permission_denial_keep_diagnostics_without_resend(self):
        self.allow_small_scope()
        rejections = (({'code': 200, 'needCheck': 1}, 'mes_confirmation_required'),
                      ({'code': 3500060}, 'no_permission'))
        for ack, reason in rejections:
            with self.subTest(reason=reason):
                mes = CriterionMes(1)
                mes.task_ack_override = ack
                result = self.apply(mes, force_finish=True)
                self.assertEqual(result['task_counts'], {'rejected': 1})
                self.assertEqual(result['task_results'][0]['reason'], reason)
                self.assertEqual([body['taskId'] for _, body in mes.task_writes()], [1])
                self.assertFalse(mes.writes())

    def test_close_failed_reason_is_preserved_and_not_reverse_eligible(self):
        self.allow_small_scope()
        mes = CriterionMes(2)
        mes.tasks.clear()
        mes.fail.add('GD-0001')
        result = self.apply(mes, max_close=1)
        self.assertEqual(result['counts'], {'rejected': 1, 'not_attempted': 1})
        self.assertEqual(mes.closed_codes(), ['GD-0001'])
        rejected = next(row for row in result['results'] if row['outcome'] == 'rejected')
        self.assertEqual(rejected['failed_reason'], 'synthetic rejection')
        self.assertEqual(result['close_failure_reasons'], [{'reason': 'synthetic rejection', 'count': 1}])
        self.assertFalse(result['reverse_candidates'])

    def test_consecutive_batch_close_rejections_stop_the_next_batch(self):
        self.allow_small_scope()
        mes = CriterionMes(32)
        mes.tasks.clear()
        mes.fail.update(f'GD-{index:04}' for index in range(1, 31))
        result = self.apply(mes)
        self.assertEqual([len(batch['workOrderCodeList']) for batch in mes.writes()], [30])
        self.assertEqual(result['counts'], {'rejected': 30, 'not_sent': 2})
        self.assertEqual(result['close_stop_reason'], 'consecutive_close_rejections')
        self.assertEqual(result['close_failure_reasons'], [{'reason': 'synthetic rejection', 'count': 30}])
        self.assertFalse(result['reverse_candidates'])

    def test_recent_activity_after_review_blocks_close(self):
        self.allow_small_scope()
        mes = CriterionMes(2)
        mes.tasks.clear()
        snapshot = cleanup.discover(mes)
        mes.orders['GD-0001']['updatedAt'] = epoch('2026-11-06')
        result = self.apply(mes, snapshot)
        self.assertEqual(result['counts'], {'blocked': 1, 'confirmed': 1})
        self.assertEqual(mes.closed_codes(), ['GD-0002'])
