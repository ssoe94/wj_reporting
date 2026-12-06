"""Explicit one-off operation; never enabled by ordinary task-action flags."""
import json

from django.core.management.base import BaseCommand, CommandError

from production.mes_legacy_cleanup import CleanupBlocked, apply_cleanup, discover, mes_sender


class Command(BaseCommand):
    help = 'Review legacy ZS tasks; apply only the reviewed 2026-12-06 cleanup scope.'
    requires_system_checks = []

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry-run', action='store_true', help='Default: read only.')
        mode.add_argument('--apply', action='store_true')
        parser.add_argument('--expected-digest', help='Exact SHA256 printed by the reviewed dry-run.')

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
                if any(key != 'confirmed' and value for key, value in result['counts'].items()):
                    raise CommandError('Cleanup stopped; review results. Do not retry uncertain writes.')
        except CleanupBlocked as error:
            raise CommandError(str(error)) from None
        except CommandError:
            raise
        except Exception:
            # No provider exception/traceback URLs (tokens) in Render logs.
            raise CommandError('Cleanup stopped: read evidence unavailable; no automatic retry.') from None
