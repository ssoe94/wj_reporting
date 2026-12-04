"""Explicit operator tool: preview by default, never invoked by a GET."""
from datetime import date, timedelta
import json
from time import perf_counter
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from injection.cycle_time_history import business_date_at
from injection.production_overview import calculate_day
from injection.production_overview_snapshot import refresh_day


class Command(BaseCommand):
    help = 'Preview closed injection mart dates; --apply explicitly saves each day.'

    def add_arguments(self, parser):
        parser.add_argument('--start', required=True)
        parser.add_argument('--end', required=True)
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        try:
            start, end = date.fromisoformat(options['start']), date.fromisoformat(options['end'])
        except ValueError:
            raise CommandError('Use YYYY-MM-DD dates.')
        if start > end or end >= business_date_at(timezone.now()):
            raise CommandError('Choose a valid closed business-day range.')
        day = start
        while day <= end:
            if options['apply']:
                result = refresh_day(day, force=True)
            else:
                started = perf_counter()
                calculated = calculate_day(day)
                machines = calculated['machines']
                rows = [row for machine in machines for row in machine['rows']]
                result = {
                    'date': day.isoformat(), 'status': 'dry-run',
                    'machine_count': len(machines), 'plan_row_count': len(rows),
                    'observed_null_machine_count': sum(machine['observed_qty'] is None for machine in machines),
                    'missing_standard_ct_row_count': sum(row['standard_ct'] is None for row in rows),
                    'elapsed_ms': round((perf_counter() - started) * 1000, 1),
                }
            self.stdout.write(json.dumps(result, ensure_ascii=False))
            day += timedelta(days=1)
