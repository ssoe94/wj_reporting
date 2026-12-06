"""Read and apply the September 2026 work-order cleanup as a one-off command."""

from django.core.management.base import CommandError

from production.mes_legacy_cleanup import CleanupBlocked, mes_sender
from production.mes_legacy_cleanup_pre_sept import apply_cleanup, discover

from .cleanup_legacy_injection_tasks import Command as FixtureCommand


class Command(FixtureCommand):
    help = (
        'Review unclosed work orders created before 2026-09-01 CST across all processes. '
        'Apply requires a matching reviewed dry-run digest and a scope of 600–700 orders.'
    )

    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument('--include-recent', action='store_true',
                            help='Include orders last updated on or after 2026-11-06 CST.')
        parser.add_argument('--max-close', type=int,
                            help='Close only the first N eligible orders; N must be positive.')

    def handle(self, *args, **options):
        expected_digest = options.get('expected_digest')
        if options['apply'] and not expected_digest:
            raise CommandError('--apply requires the reviewed --expected-digest.')
        mode = {key: options.get(key, False) for key in ('force_finish', 'include_recent')}
        limits = {key: options.get(key) for key in ('max_tasks', 'max_close')}
        for key, limit in limits.items():
            if limit is not None and (type(limit) is not int or limit < 1):
                raise CommandError(f'--{key.replace("_", "-")} must be a positive integer.')
        try:
            snapshot = discover(mes_sender, **mode)
            summary = {key: value for key, value in snapshot.items() if key not in ('orders', 'excluded')}
            self.emit({**summary, **limits})
            for kind in ('orders', 'excluded'):
                for order in snapshot[kind]:
                    self.emit({'event': kind, **order})
            if not options['apply']:
                return
            result = apply_cleanup(mes_sender, snapshot, expected_digest, self.emit, **mode, **limits)
            self.emit(result)
            tasks_ok = {'confirmed', 'already_final'}
            orders_ok = {'confirmed', 'already_closed'}
            if limits['max_tasks'] is not None:
                tasks_ok.add('not_attempted')
                # Orders containing tasks intentionally left open cannot close.
                pending = {row['work_order_code'] for row in result['task_results']
                           if row['outcome'] == 'not_attempted'}
            else:
                pending = set()
            if limits['max_close'] is not None:
                orders_ok.add('not_attempted')
            if (result['stop_reason'] or result['close_stop_reason']
                    or not set(result['task_counts']) <= tasks_ok
                    or any(row['outcome'] not in orders_ok
                           and not (row['outcome'] == 'skipped_tasks_not_final'
                                    and row['work_order_code'] in pending)
                           for row in result['results'])):
                raise CommandError('Cleanup incomplete; review the results before any further writes.')
        except CleanupBlocked as error:
            raise CommandError(str(error)) from None
        except CommandError:
            raise
        except Exception:
            raise CommandError('Cleanup stopped: evidence unavailable; no automatic retry.') from None
