"""Explicit one-off operation; never enabled by ordinary task-action flags."""
import json

from django.core.management.base import BaseCommand, CommandError

from production.mes_legacy_cleanup import CleanupBlocked, apply_cleanup, discover, mes_sender


class Command(BaseCommand):
    help = (
        'Review the approved 2026-12-06 legacy ZS task scope (read-only by default). '
        'Apply finishes tasks with reported quantity > 0, irreversibly cancels tasks with 0, '
        'then closes work orders only when all their tasks are final.'
    )
    requires_system_checks = []

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry-run', action='store_true',
                          help='Default: read only; print the manifest, digest and finish/cancel action counts.')
        mode.add_argument('--apply', action='store_true',
                          help='Finalize reviewed tasks, then close eligible orders; cancellation cannot be reversed.')
        parser.add_argument('--expected-digest',
                            help='Required for --apply: exact SHA256 of the reviewed task actions and scope.')

    def emit(self, payload):
        self.stdout.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        self.stdout.flush()

    def handle(self, *args, **options):
        if options['apply'] and not options.get('expected_digest'):
            raise CommandError('--apply requires the reviewed --expected-digest.')
        try:
            snapshot = discover(mes_sender)
            self.emit({key: value for key, value in snapshot.items() if key not in ('orders', 'excluded')})
            for kind in ('orders', 'excluded'):
                for group in snapshot[kind]:
                    self.emit({'event': kind, **group})
            if options['apply']:
                result = apply_cleanup(mes_sender, snapshot, options['expected_digest'], self.emit)
                self.emit(result)
                if any(outcome != 'confirmed' and count
                       for field in ('task_counts', 'counts')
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
