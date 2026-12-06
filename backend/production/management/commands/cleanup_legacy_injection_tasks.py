"""Explicit one-off operation; never enabled by ordinary task-action flags."""
import json

from django.core.management.base import BaseCommand, CommandError

from production.mes_legacy_cleanup import CleanupBlocked, apply_cleanup, discover, mes_sender


class Command(BaseCommand):
    help = (
        'Review the fixed 2026-12-06 legacy ZS work-order fixture (read-only by default). '
        'Apply cancels waiting tasks, finishes running tasks, resumes then finishes paused tasks, '
        'and closes work orders only when all their tasks are final.'
    )
    requires_system_checks = []

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry-run', action='store_true',
                          help='Default: read only; print the fixture scope, states, planned actions and digest.')
        mode.add_argument('--apply', action='store_true',
                          help='Finalize reviewed tasks, then close eligible orders; cancellation cannot be reversed.')
        parser.add_argument('--expected-digest',
                            help='Required for --apply: exact SHA256 of the reviewed actions, force option and scope.')
        parser.add_argument('--force-finish', action='store_true',
                            help='Explicitly send forceFinish=true for finish steps; defaults to false.')
        parser.add_argument('--max-tasks', type=int,
                            help='Process only the first N writable tasks in manifest order; N must be positive.')

    def emit(self, payload):
        self.stdout.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        self.stdout.flush()

    def handle(self, *args, **options):
        if options['apply'] and not options.get('expected_digest'):
            raise CommandError('--apply requires the reviewed --expected-digest.')
        force_finish = options.get('force_finish', False)
        max_tasks = options.get('max_tasks')
        if type(force_finish) is not bool:
            raise CommandError('--force-finish must be a boolean option.')
        if max_tasks is not None and (type(max_tasks) is not int or max_tasks < 1):
            raise CommandError('--max-tasks must be a positive integer.')
        try:
            snapshot = discover(mes_sender, force_finish=force_finish)
            summary = {key: value for key, value in snapshot.items() if key not in ('orders', 'excluded')}
            if max_tasks is not None:
                summary['max_tasks'] = max_tasks
            self.emit(summary)
            for kind in ('orders', 'excluded'):
                for group in snapshot[kind]:
                    self.emit({'event': kind, **group})
            if options['apply']:
                result = apply_cleanup(mes_sender, snapshot, options['expected_digest'], self.emit,
                                       force_finish=force_finish, max_tasks=max_tasks)
                self.emit(result)
                successful = {
                    'task_counts': {'confirmed', 'already_final'},
                    'counts': {'confirmed', 'already_closed'},
                }
                if max_tasks is not None:
                    for allowed in successful.values():
                        allowed.add('not_attempted')
                if result.get('stop_reason') or any(
                        outcome not in allowed and count
                        for field, allowed in successful.items()
                        for outcome, count in result[field].items()):
                    raise CommandError(
                        'Cleanup incomplete; review task and order results. '
                        'Do not retry uncertain writes. Cancelled tasks cannot be reversed.')
        except CleanupBlocked as error:
            raise CommandError(str(error)) from None
        except CommandError:
            raise
        except Exception:
            # No provider exception/traceback URLs (tokens) in Render logs.
            raise CommandError('Cleanup stopped: read evidence unavailable; no automatic retry.') from None
