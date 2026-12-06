from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from production.mes_progress import fetch_all_progress_reports
from production.plan_lifecycle_report_sync import prepare_report_row
from production.models import ProductionMesReportRecord


class Command(BaseCommand):
    help = 'Sync MES progress reports into ProductionMesReportRecord.'

    def add_arguments(self, parser):
        parser.add_argument('--mode', choices=['auto', 'initial', 'incremental'], default='auto')
        parser.add_argument('--initial-hours', type=int, default=24)
        parser.add_argument('--incremental-minutes', type=int, default=5)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        mode = options['mode']
        initial_hours = max(1, int(options['initial_hours']))
        incremental_minutes = max(1, int(options['incremental_minutes']))
        dry_run = bool(options['dry_run'])

        now = timezone.now().astimezone(timezone.get_default_timezone())
        has_existing = ProductionMesReportRecord.objects.exists()
        if mode == 'auto':
            mode = 'incremental' if has_existing else 'initial'

        if mode == 'initial':
            start_dt = now - timedelta(hours=initial_hours)
        else:
            start_dt = now - timedelta(minutes=incremental_minutes)

        report_time_from = int(start_dt.timestamp() * 1000)
        report_time_to = int(now.timestamp() * 1000)

        rows = fetch_all_progress_reports(
            report_time_from=report_time_from,
            report_time_to=report_time_to,
        )

        prepared = []
        skipped = 0
        for row in rows:
            payload = prepare_report_row(row)
            if payload is None:
                skipped += 1
                continue
            prepared.append(payload)

        created = 0
        updated = 0
        if not dry_run:
            with transaction.atomic():
                for payload in prepared:
                    _, was_created = ProductionMesReportRecord.objects.update_or_create(
                        report_record_detail_id=payload['report_record_detail_id'],
                        defaults=payload,
                    )
                    if was_created:
                        created += 1
                    else:
                        updated += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"[MES Progress Sync] mode={mode} range=({start_dt.isoformat()} -> {now.isoformat()}) "
                f"raw={len(rows)} prepared={len(prepared)} skipped={skipped} "
                f"created={created} updated={updated} dry_run={dry_run}"
            )
        )
        # Reuse this existing cron after the primary MES transaction succeeds.
        # LG starts a new round at most every 30 minutes. A bounded unfinished
        # round resumes on later ticks, without delaying the next MES tick for
        # a full fleet scan. Dry runs never run the side task.
        if not dry_run:
            try:
                from production.plan_lifecycle_tracking import sync_daily_tracking
                tracking = sync_daily_tracking()
                self.stdout.write(f'[Daily order tracking] {tracking}')
            except Exception:
                self.stderr.write('[Daily order tracking] Deferred; MES report sync completed successfully.')
            try:
                from production.plan_lifecycle_report_sync import sync_due_order_reports
                report_proof = sync_due_order_reports(now=now)
                self.stdout.write(f'[Daily order report proof] {report_proof}')
            except Exception:
                self.stderr.write('[Daily order report proof] Deferred; unproven orders stay pending.')
            try:
                from production.plan_lifecycle import run_automatic_shift
                shift = run_automatic_shift()
                self.stdout.write(f'[Daily order shift] {shift}')
            except Exception:
                self.stderr.write('[Daily order shift] Deferred; MES report sync completed successfully.')
            try:
                from lgent.continuous import run
                result=run(60,min_interval_seconds=1800)
                self.stdout.write(f'[LGENT shared cron] {result}')
            except Exception:
                # Includes rollout before additive LGENT migration is applied.
                # LG failure must not turn a successful MES sync into failure;
                # provider exception details can contain credentials/URLs.
                self.stderr.write('[LGENT shared cron] Deferred; MES sync completed successfully.')
