#!/usr/bin/env python
"""
BLACKLAKE MES API毳?靷毄頃?靷稖旮?氇媹韯半 靹滊箘鞀?
resources parameter monitoring API毳?韱淀暣 鞁れ牅 靸濎偘 雿办澊韯?臁绊殞
"""
import os
import time
import requests
import pytz
import logging
from bisect import bisect_right
from collections import defaultdict
from types import SimpleNamespace
from typing import Any, List, Dict, Optional, Callable, Tuple
from datetime import datetime, timedelta, timezone as datetime_timezone
from django.core.cache import cache
from django.utils import timezone
from django.db import connection, transaction
from django.db.models import Q, Subquery
from django.db.models.functions import TruncHour
from inventory.mes import get_access_token, MES_BASE_URL, MES_ROUTE_BASE
from injection.machine_display import display_tonnage
from injection.models import InjectionMonitoringRecord, InjectionMonitoringRollup, adjust_monitoring_capacity
from production.counter_utils import calculate_counter_increment


# BLACKLAKE API 鞐旊摐韽澑韸?
RESOURCE_MONITOR_ENDPOINT = '/resource/open/v1/resource_monitor/_page_list'
SNAPSHOT_UPDATE_LOCK_KEY = 2026051101
SNAPSHOT_UPDATE_CACHE_LOCK_KEY = 'injection:snapshot-update:lock'

# 頇橁步 靹れ爼 (靹る箘旖旊摐/韺岆澕氙疙劙旖旊摐 毵ろ晳)
MES_DEVICE_CODE_MAP = os.getenv('MES_DEVICE_CODE_MAP', '')  # 鞓? "1:EQP001,2:EQP002"
MES_DEVICE_CODE_PREFIX = os.getenv('MES_DEVICE_CODE_PREFIX', '')  # 鞓? "EQP" (鞐嗢溂氅?旮瓣硠氩堩樃 氍胳瀽鞐?靷毄)
MES_PARAM_CODE_PROD = os.getenv('MES_PARAM_CODE_PROD', '')  # production param code
MES_PARAM_CODE_TEMP = os.getenv('MES_PARAM_CODE_TEMP', '')  # oil temp param code
MES_PARAM_CODE_POWER = os.getenv('MES_PARAM_CODE_POWER', '')  # power/energy param code
MES_PARAM_ID_PROD = os.getenv('MES_PARAM_ID_PROD', '')      # production param id
MES_PARAM_ID_TEMP = os.getenv('MES_PARAM_ID_TEMP', '')      # oil temp param id
MES_PARAM_ID_POWER = os.getenv('MES_PARAM_ID_POWER', '')    # power/energy param id

# 頂勲鞝濏姼 旮半掣臧?頇曥澑霅?臧?. 頇橁步氤€靾橁皜 鞛堨溂氅?頇橁步氤€靾?鞖办劆
if not MES_PARAM_ID_PROD:
    MES_PARAM_ID_PROD = '1741659367715995'
if not MES_PARAM_ID_TEMP:
    MES_PARAM_ID_TEMP = '1741230035347466'

class MESResourceService:
    """BLACKLAKE MES 자원 파라미터 모니터링 서비스"""
    def __init__(self):
        # MES BASE 臁绊暕: 頇橁步氤€靾橃棎 route 臧€ 韽暔霅橃柎 鞛堨溂氅?攴鸽寑搿?靷毄, 鞎勲媹氅?route 鞝戫暕
        self.base_url = MES_BASE_URL if '/api/openapi/domain/web/v1/route' in MES_BASE_URL else f"{MES_BASE_URL}{MES_ROUTE_BASE}"
        self.endpoint = RESOURCE_MONITOR_ENDPOINT

        # 靹る箘 旖旊摐 毵ろ晳 韰岇澊敫?韺岇嫳
        self.device_code_map: dict[str, str] = {}
        if MES_DEVICE_CODE_MAP:
            try:
                # 甑秳鞛?',' 搿?攵勲Μ, 臧?頃鞚€ '氩堩樃:旖旊摐'
                for pair in [p.strip() for p in MES_DEVICE_CODE_MAP.split(',') if p.strip()]:
                    k, v = [x.strip() for x in pair.split(':', 1)]
                    self.device_code_map[str(int(k))] = v
            except Exception:
                # 鞛橂霅?順曥嫕鞚措┐ 氍挫嫓頃橁碃 旮半掣 毵ろ晳 靷毄
                self.device_code_map = {}

        # 頇橁步氤€靾橁皜 鞐嗢溂氅?頂勲鞝濏姼 旮半掣 毵ろ晳(1~17??)鞚?靷毄
        if not self.device_code_map:
            self.device_code_map = {
                '1': '850T-1',
                '2': '850T-2',
                '3': '1300T-3',
                '4': '1400T-4',
                '5': '1400T-5',
                '6': '2500T-6',
                # The MES telemetry identity stays 1300T-7; physical tonnage is 1800T.
                '7': '1300T-7',
                '8': '850T-8',
                '9': '850T-9',
                '10': '650T-10',
                '11': '550T-11',
                '12': '550T-12',
                '13': '450T-13',
                '14': '850T-14',
                '15': '650T-15',
                '16': '1050T-16',
                '17': '1200T-17',
            }
        # The temporary 1800T MES rename was reverted. Physical display tonnage
        # is separate from the process resource key, including old overrides.
        if self.device_code_map.get('7') == '1800T-7':
            self.device_code_map['7'] = '1300T-7'

    def _map_machine_to_device_code(self, machine_number: int) -> str:
        key = str(machine_number)
        if key in self.device_code_map:
            return self.device_code_map[key]
        if MES_DEVICE_CODE_PREFIX:
            return f"{MES_DEVICE_CODE_PREFIX}{machine_number}"
        return key
    def get_resource_monitoring_data(
        self,
        device_code: str,
        begin_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        param_codes: Optional[List[str]] = None,
        page: int = 1,
        size: int = 1000,
        param_types: Optional[List[int]] = [0],
        max_total_records: int = 10000
    ) -> Dict:
        """Fetch resource monitoring data from MES (merges paged results)."""
        token = get_access_token()
        url = f"{self.base_url}{self.endpoint}?access_token={token}"

        if not end_time:
            end_time = datetime.now()
        if not begin_time:
            begin_time = end_time - timedelta(hours=1)

        begin_timestamp = int(begin_time.timestamp() * 1000)
        end_timestamp = int(end_time.timestamp() * 1000)

        request_body = {
            "deviceCode": device_code,
            "beginRecordTime": begin_timestamp,
            "endRecordTime": end_timestamp,
            "page": page,
            "size": size,
            "selectFlag": 0
        }
        if param_types is not None:
            request_body["paramTypes"] = param_types

        power_code = MES_PARAM_CODE_POWER or None
        if param_codes:
            request_body["paramCodeList"] = param_codes
        else:
            env_codes: list[str] = []
            if MES_PARAM_CODE_PROD:
                env_codes.append(MES_PARAM_CODE_PROD)
            if MES_PARAM_CODE_TEMP:
                env_codes.append(MES_PARAM_CODE_TEMP)
            if MES_PARAM_CODE_POWER:
                env_codes.append(MES_PARAM_CODE_POWER)
            if env_codes:
                request_body["paramCodeList"] = env_codes

        def fetch(body: Dict) -> Dict:
            collected_list: List[Dict] = []
            current_page = page
            for _ in range(100):  # Max 100 pages
                body_page = {**body, 'page': current_page}
                response = requests.post(url, json=body_page, timeout=30)
                if response.status_code == 401:
                    token = get_access_token(force_refresh=True)
                    url_retry = f"{self.base_url}{self.endpoint}?access_token={token}"
                    response = requests.post(url_retry, json=body_page, timeout=30)

                response.raise_for_status()
                result = response.json()
                if result.get('code') != 200:
                    error_msg = result.get('message', 'Unknown MES API error')
                    raise Exception(f'MES API error: {error_msg}')

                data = result.get('data', {}) or {}
                page_list = data.get('list', []) or []
                collected_list.extend(page_list)

                if len(collected_list) >= max_total_records:
                    break
                if len(page_list) < size:
                    break
                current_page += 1

            return {
                'list': collected_list,
                'page': page,
                'total': len(collected_list)
            }

        try:
            return fetch(request_body)
        except Exception as e:
            msg = str(e)
            # If MES rejects power code, retry once without it to keep prod/temp flowing.
            if power_code and ('参数定义' in msg or 'param definition' in msg or '不存在' in msg or '电能' in msg):
                logging.getLogger(__name__).warning(
                    "MES power code '%s' rejected for device %s, retrying without power code", power_code, device_code
                )
                codes = [c for c in request_body.get("paramCodeList", []) if c != power_code]
                if codes:
                    request_body["paramCodeList"] = codes
                else:
                    request_body.pop("paramCodeList", None)
                return fetch(request_body)

            print(f"MES API error for device {device_code}: {msg}")
            raise

    @staticmethod
    def _capacity_snapshot_fields(machine_name, measurement, collected_at):
        source_ms, value = measurement
        counter = adjust_monitoring_capacity(machine_name, value)
        return {
            'capacity': counter,
            'capacity_source_value': counter,
            'capacity_source_timestamp': datetime.fromtimestamp(source_ms / 1000, tz=datetime_timezone.utc),
            'capacity_collected_at': collected_at,
        }

    def _parse_raw_records(self, data_list: List[Dict]) -> tuple[list, list, list]:
        """Helper to parse raw MES records into production, temperature, and power lists."""
        prod_records = []
        temp_records = []
        power_records = []
        for rec in data_list:
            name = (rec.get('paramName') or '').lower()
            ts = rec.get('recordTime') or rec.get('ts')
            try:
                val = float(rec.get('val')) if rec.get('val') not in (None, '') else None
            except (ValueError, TypeError):
                val = None
            
            if not ts or val is None:
                continue

            pid = str(rec.get('paramId') or '')
            pcode = str(rec.get('paramCode') or '')
            if MES_PARAM_ID_PROD and pid == str(MES_PARAM_ID_PROD):
                prod_records.append((ts, val)); continue
            if MES_PARAM_ID_TEMP and pid == str(MES_PARAM_ID_TEMP):
                temp_records.append((ts, val)); continue
            if MES_PARAM_ID_POWER and pid == str(MES_PARAM_ID_POWER):
                power_records.append((ts, val)); continue
            if MES_PARAM_CODE_POWER and pcode == str(MES_PARAM_CODE_POWER):
                power_records.append((ts, val)); continue
            if '鐢佃兘' in name or '鐢甸噺' in name or '电能' in name or '电量' in name or ('电能' in pcode):
                power_records.append((ts, val)); continue

            if any(k in name for k in ['production', 'output', 'capacity']):
                prod_records.append((ts, val))
            elif any(k in name for k in ['temperature', 'temp', 'oil']):
                temp_records.append((ts, val))
            elif any(k in name for k in ['energy', 'power', 'kwh']):
                power_records.append((ts, val))
        return prod_records, temp_records, power_records

    def _save_monitoring_records(self, machine_num: int, device_code: str, prod_records: list, temp_records: list, power_records: list):
        cst = pytz.timezone('Asia/Shanghai')
        
        all_records: dict[datetime, dict[str, float]] = {}

        for ts_ms, val in prod_records:
            ts = datetime.fromtimestamp(ts_ms / 1000, tz=cst).replace(microsecond=0)
            if ts not in all_records:
                all_records[ts] = {}
            all_records[ts]['prod'] = val

        for ts_ms, val in temp_records:
            ts = datetime.fromtimestamp(ts_ms / 1000, tz=cst).replace(microsecond=0)
            if ts not in all_records:
                all_records[ts] = {}
            all_records[ts]['temp'] = val

        for ts_ms, val in power_records:
            ts = datetime.fromtimestamp(ts_ms / 1000, tz=cst).replace(microsecond=0)
            if ts not in all_records:
                all_records[ts] = {}
            all_records[ts]['power'] = val

        records_to_create = [
            InjectionMonitoringRecord(
                device_code=device_code,
                timestamp=ts,
                machine_name=f'{machine_num}호기',
                capacity=adjust_monitoring_capacity(f'{machine_num}호기', values.get('prod')),
                oil_temperature=values.get('temp'),
                power_kwh=values.get('power'),
            )
            for ts, values in all_records.items()
        ]
        
        if records_to_create:
            InjectionMonitoringRecord.objects.bulk_create(records_to_create, ignore_conflicts=True)

    def _build_time_slots(
        self,
        interval_type: str = '30min',
        columns: int = 13,
        reference_time: Optional[datetime] = None,
        use_exact_latest: bool = False,
    ) -> List[Dict]:
        cst = pytz.timezone('Asia/Shanghai')
        current_time = reference_time or datetime.now(cst)

        time_slots: List[Dict] = []
        if interval_type == '1min':
            for i in range(columns, 0, -1):
                minutes_back = i - 1
                slot_time = current_time - timedelta(minutes=minutes_back)
                slot_time = slot_time.replace(second=0, microsecond=0)

                time_diff = current_time - slot_time
                minutes_diff = int(time_diff.total_seconds() / 60)
                label = f"{minutes_diff} min" if minutes_diff < 60 else f"{minutes_diff // 60} h"

                time_slots.append({
                    'hour_offset': i,
                    'time': slot_time.isoformat(),
                    'label': label,
                    'interval_minutes': 1
                })
        elif interval_type == '2min':
            for i in range(columns, 0, -1):
                minutes_back = (i - 1) * 2
                slot_time = current_time - timedelta(minutes=minutes_back)
                floored = (slot_time.minute // 2) * 2
                slot_time = slot_time.replace(minute=floored, second=0, microsecond=0)

                time_diff = current_time - slot_time
                minutes_diff = int(time_diff.total_seconds() / 60)
                label = f"{minutes_diff} min" if minutes_diff < 60 else f"{minutes_diff // 60} h"

                time_slots.append({
                    'hour_offset': i,
                    'time': slot_time.isoformat(),
                    'label': label,
                    'interval_minutes': 2
                })
        elif interval_type == '10min':
            for i in range(columns, 0, -1):
                minutes_back = (i - 1) * 10
                slot_time = current_time - timedelta(minutes=minutes_back)
                if i == 1 and use_exact_latest:
                    slot_time = slot_time.replace(second=0, microsecond=0)
                else:
                    floored = (slot_time.minute // 10) * 10
                    slot_time = slot_time.replace(minute=floored, second=0, microsecond=0)

                time_diff = current_time - slot_time
                minutes_diff = int(time_diff.total_seconds() / 60)
                label = f"{minutes_diff} min" if minutes_diff < 60 else f"{minutes_diff // 60} h"

                time_slots.append({
                    'hour_offset': i,
                    'time': slot_time.isoformat(),
                    'label': label,
                    'interval_minutes': 10
                })
        elif interval_type == '30min':
            for i in range(columns, 0, -1):
                minutes_back = (i - 1) * 30
                slot_time = current_time - timedelta(minutes=minutes_back)
                if slot_time.minute < 30:
                    slot_time = slot_time.replace(minute=0, second=0, microsecond=0)
                else:
                    slot_time = slot_time.replace(minute=30, second=0, microsecond=0)

                time_diff = current_time - slot_time
                hours_diff = time_diff.total_seconds() / 3600
                if hours_diff < 1:
                    label = f"{int(time_diff.total_seconds() / 60)} min"
                else:
                    label = f"{hours_diff:.1f} h"

                time_slots.append({
                    'hour_offset': i,
                    'time': slot_time.isoformat(),
                    'label': label,
                    'interval_minutes': 30
                })
        elif interval_type == '1day':
            day_start = current_time.replace(hour=0, minute=0, second=0, microsecond=0)
            for i in range(columns - 1, -1, -1):
                slot_time = day_start - timedelta(days=i)
                label = 'today' if i == 0 else f'{i}d ago'
                time_slots.append({
                    'hour_offset': i * 24,
                    'time': slot_time.isoformat(),
                    'label': label,
                    'interval_minutes': 1440
                })
        else: # '1hour'
            for i in range(columns - 1, -1, -1):
                slot_time = current_time - timedelta(hours=i)
                slot_time = slot_time.replace(minute=0, second=0, microsecond=0)
                time_slots.append({
                    'hour_offset': i,
                    'time': slot_time.isoformat(),
                    'label': f'{i} h' if i > 0 else 'now',
                    'interval_minutes': 60
                })

        return time_slots

    def _floor_bucket_start(self, value: datetime, bucket_minutes: int) -> datetime:
        cst = pytz.timezone('Asia/Shanghai')
        local_value = value.astimezone(cst)
        day_start = local_value.replace(hour=0, minute=0, second=0, microsecond=0)
        elapsed_minutes = int((local_value - day_start).total_seconds() // 60)
        bucket_index = elapsed_minutes // bucket_minutes
        return day_start + timedelta(minutes=bucket_index * bucket_minutes)

    def upsert_monitoring_rollups(
        self,
        start_time: datetime,
        end_time: datetime,
        bucket_minutes: int = 60,
    ) -> int:
        """
        Store bucketed shot counts before compacting raw monitoring records.

        The source counter is cumulative. Positive deltas are distributed across
        the elapsed interval between samples in proportion to bucket overlap.
        This estimates when the output occurred; it is not measured run time.
        """
        if bucket_minutes <= 0 or start_time >= end_time:
            return 0

        cst = pytz.timezone('Asia/Shanghai')
        start_time = start_time.astimezone(cst)
        end_time = end_time.astimezone(cst)
        machine_names = [f'{machine_num}호기' for machine_num in range(1, 18)]
        updated_count = 0

        for machine_name in machine_names:
            records = list(
                InjectionMonitoringRecord.objects
                .filter(
                    machine_name=machine_name,
                    timestamp__gte=start_time,
                    timestamp__lt=end_time,
                    capacity__isnull=False,
                    capacity__gte=0,
                )
                .order_by('timestamp')
            )
            if not records:
                continue

            baseline = (
                InjectionMonitoringRecord.objects
                .filter(
                    machine_name=machine_name,
                    timestamp__lt=start_time,
                    capacity__isnull=False,
                    capacity__gte=0,
                )
                .order_by('-timestamp')
                .first()
            )

            prev_capacity = baseline.capacity if baseline else None
            prev_time = baseline.timestamp if baseline else None
            prev_device_code = baseline.device_code if baseline else None
            grouped: Dict[tuple[datetime, str], Dict[str, Any]] = {}

            def ensure_grouped_bucket(bucket_start: datetime, record: InjectionMonitoringRecord, start_capacity: Optional[float]) -> Dict[str, Any]:
                return grouped.setdefault((bucket_start, record.device_code), {
                    'machine_name': record.machine_name,
                    'device_code': record.device_code,
                    'shot_count': 0.0,
                    'active_minutes': 0.0,
                    'sample_count': 0,
                    'start_capacity': start_capacity,
                    'end_capacity': record.capacity,
                    'max_power_kwh': record.power_kwh,
                })

            for record in records:
                if record.device_code != prev_device_code:
                    # A renamed MES resource starts a new counter series. The
                    # first reading is evidence of collection, not output.
                    prev_capacity = None
                    prev_time = None
                bucket_start = self._floor_bucket_start(record.timestamp, bucket_minutes)
                bucket = ensure_grouped_bucket(bucket_start, record, prev_capacity)
                bucket['sample_count'] = int(bucket['sample_count'] or 0) + 1
                bucket['device_code'] = record.device_code
                bucket['machine_name'] = record.machine_name
                bucket['end_capacity'] = record.capacity
                if record.power_kwh is not None:
                    previous_power = bucket.get('max_power_kwh')
                    bucket['max_power_kwh'] = max(float(previous_power), record.power_kwh) if previous_power is not None else record.power_kwh

                if prev_capacity is not None and record.capacity is not None:
                    delta = calculate_counter_increment(prev_capacity, record.capacity)
                    if delta > 0:
                        if prev_time is not None:
                            interval_start = max(prev_time.astimezone(cst), start_time)
                            interval_end = record.timestamp.astimezone(cst)
                            interval_minutes = max(0.0, (interval_end - interval_start).total_seconds() / 60)
                            cursor = interval_start
                            while cursor < interval_end:
                                target_bucket_start = self._floor_bucket_start(cursor, bucket_minutes)
                                target_bucket_end = target_bucket_start + timedelta(minutes=bucket_minutes)
                                overlap_end = min(target_bucket_end, interval_end)
                                overlap_minutes = max(0.0, (overlap_end - cursor).total_seconds() / 60)
                                if overlap_minutes > 0 and target_bucket_start >= start_time and target_bucket_start < end_time:
                                    target_bucket = ensure_grouped_bucket(target_bucket_start, record, prev_capacity)
                                    target_bucket['device_code'] = record.device_code
                                    target_bucket['machine_name'] = record.machine_name
                                    target_bucket['end_capacity'] = record.capacity
                                    target_bucket['shot_count'] = float(target_bucket['shot_count'] or 0) + (delta * (overlap_minutes / interval_minutes))
                                    target_bucket['active_minutes'] = min(
                                        float(target_bucket['active_minutes'] or 0) + overlap_minutes,
                                        float(bucket_minutes),
                                    )
                                if overlap_end <= cursor:
                                    break
                                cursor = overlap_end
                        else:
                            bucket['shot_count'] = float(bucket['shot_count'] or 0) + delta
                            bucket['active_minutes'] = min(
                                float(bucket['active_minutes'] or 0) + 1.0,
                                float(bucket_minutes),
                            )

                prev_capacity = record.capacity
                prev_time = record.timestamp
                prev_device_code = record.device_code

            for (bucket_start, _device_code), values in grouped.items():
                InjectionMonitoringRollup.objects.update_or_create(
                    device_code=str(values['device_code']),
                    bucket_start=bucket_start,
                    bucket_minutes=bucket_minutes,
                    defaults={
                        'machine_name': str(values['machine_name']),
                        'shot_count': round(float(values['shot_count'] or 0), 3),
                        'active_minutes': round(float(values['active_minutes'] or 0), 3),
                        'sample_count': int(values['sample_count'] or 0),
                        'start_capacity': values['start_capacity'],
                        'end_capacity': values['end_capacity'],
                        'max_power_kwh': values['max_power_kwh'],
                    },
                )
                updated_count += 1

        return updated_count

    def _build_bucket_rollup_matrix(
        self,
        start_time: datetime,
        end_time: datetime,
        machine_numbers: List[int],
        actual_matrix: Dict[str, List[float]],
        source_time_slots: List[Dict],
        bucket_minutes: int = 30,
        provenance: Optional[Dict[str, Any]] = None,
        observed_matrix: Optional[Dict[str, List[bool]]] = None,
        observed_device_matrix: Optional[Dict[str, List[set[str]]]] = None,
    ) -> Tuple[List[Dict], Dict[str, List[float]], bool]:
        cst = pytz.timezone('Asia/Shanghai')
        if bucket_minutes <= 0:
            return [], {}, False

        first_bucket = self._floor_bucket_start(start_time, bucket_minutes)
        if first_bucket < start_time.astimezone(cst):
            first_bucket += timedelta(minutes=bucket_minutes)

        rollup_slots = []
        slot_time = first_bucket
        while slot_time < end_time.astimezone(cst):
            rollup_slots.append({
                'hour_offset': len(rollup_slots),
                'time': slot_time.isoformat(),
                'label': slot_time.strftime('%H:%M'),
                'interval_minutes': bucket_minutes,
            })
            slot_time += timedelta(minutes=bucket_minutes)

        rollup_matrix: Dict[str, List[float]] = {
            str(machine_num): [0.0 for _ in rollup_slots]
            for machine_num in machine_numbers
        }
        bucket_index = {
            datetime.fromisoformat(slot['time']): index
            for index, slot in enumerate(rollup_slots)
        }
        observed_buckets = set()
        observed_device_buckets = set()

        for machine_num in machine_numbers:
            row = actual_matrix.get(str(machine_num), [])
            for slot_index, source_slot in enumerate(source_time_slots):
                source_time = datetime.fromisoformat(source_slot['time']).astimezone(cst)
                bucket_start = self._floor_bucket_start(source_time, bucket_minutes)
                target_index = bucket_index.get(bucket_start)
                if target_index is not None:
                    rollup_matrix[str(machine_num)][target_index] += float(row[slot_index] if slot_index < len(row) else 0)
                    observations = (observed_matrix or {}).get(str(machine_num), [])
                    if slot_index < len(observations) and observations[slot_index]:
                        observed_buckets.add((str(machine_num), target_index))
                    devices = (observed_device_matrix or {}).get(str(machine_num), [])
                    if slot_index < len(devices):
                        observed_device_buckets.update(
                            (str(machine_num), target_index, device_code)
                            for device_code in devices[slot_index]
                        )

        rollups = InjectionMonitoringRollup.objects.filter(
            machine_name__in=[f'{number}호기' for number in machine_numbers],
            bucket_minutes=bucket_minutes,
            bucket_start__gte=first_bucket,
            # A stored total cannot be split reliably at a partial display edge.
            bucket_start__lte=end_time - timedelta(minutes=bucket_minutes),
        )
        has_rollup_source = rollups.exists()
        if has_rollup_source:
            filled_from_rollups = set()
            for rollup in rollups:
                try:
                    machine_num = int(rollup.machine_name.replace('호기', '').strip())
                except (TypeError, ValueError):
                    continue
                target_index = bucket_index.get(rollup.bucket_start.astimezone(cst))
                if machine_num in machine_numbers and target_index is not None:
                    machine_key = str(machine_num)
                    raw_bucket_value = float(rollup_matrix[machine_key][target_index] or 0)
                    key = (machine_key, target_index)
                    if observed_device_matrix is not None:
                        use_rollup = (machine_key, target_index, rollup.device_code) not in observed_device_buckets
                    else:
                        use_rollup = key not in observed_buckets and (raw_bucket_value <= 0 or key in filled_from_rollups)
                    if use_rollup:
                        rollup_matrix[machine_key][target_index] = round(
                            raw_bucket_value + float(rollup.shot_count or 0), 3,
                        )
                        filled_from_rollups.add(key)
                        if provenance is not None:
                            provenance['stored_bucket_count'] = provenance.get('stored_bucket_count', 0) + 1

        return rollup_slots, rollup_matrix, has_rollup_source

    def update_records_from_mes(self):
        """
        Performs an incremental update for all machines based on their
        last saved timestamp in the database, fetching only snapshot data.
        """
        cst = pytz.timezone('Asia/Shanghai')
        machine_numbers = list(range(1, 18))
        
        # Use cst.localize() for proper timezone handling, avoiding historical LMT offsets.
        absolute_start_date = cst.localize(datetime(2025, 9, 19))

        for machine_num in machine_numbers:
            device_code = self._map_machine_to_device_code(machine_num)
            
            last_record = InjectionMonitoringRecord.objects.filter(machine_name=f'{machine_num}호기').order_by('-timestamp').first()
            
            # Ensure all datetimes are handled in the same timezone (CST) for consistency.
            if last_record and last_record.timestamp.astimezone(cst) > absolute_start_date:
                # Convert timestamp from DB (likely UTC) to CST before further calculations.
                begin_fetch_time = last_record.timestamp.astimezone(cst) - timedelta(minutes=30)
            else:
                begin_fetch_time = absolute_start_date
            
            end_fetch_time = datetime.now(cst)

            # Generate snapshot times (every 10 minutes)
            snapshot_times = []
            current_snapshot_time = begin_fetch_time.replace(second=0, microsecond=0)
            # Adjust to the next nearest 10-min mark if not already there
            minute_block = (current_snapshot_time.minute // 10) * 10
            if current_snapshot_time.minute % 10 != 0:
                current_snapshot_time = current_snapshot_time.replace(minute=minute_block, second=0, microsecond=0) + timedelta(minutes=10)

            while current_snapshot_time <= end_fetch_time:
                snapshot_times.append(current_snapshot_time)
                current_snapshot_time += timedelta(minutes=10) # Move to next 10-min mark

            for target_ts in snapshot_times:
                search_start = target_ts - timedelta(minutes=1)
                search_end = target_ts + timedelta(minutes=1)
                target_ts_ms = int(target_ts.timestamp() * 1000)

                try:
                    print(f"Fetching snapshot for Machine {machine_num} at {target_ts} (window: {search_start}-{search_end})...")
                    raw = self.get_resource_monitoring_data(
                        device_code=device_code,
                        begin_time=search_start,
                        end_time=search_end,
                        size=100,
                        max_total_records=500
                    ) or {}

                    data_list: List[Dict] = raw.get('list', []) or []
                    if not data_list:
                        # print(f"  - No data found for snapshot {machine_num} at {target_ts}.")
                        continue

                    prod_records, temp_records, power_records = self._parse_raw_records(data_list)

                    def pick_closest(records: list[tuple[int, float]]) -> Optional[tuple[int, float]]:
                        if not records:
                            return None
                        return min(
                            records,
                            key=lambda item: (
                                abs(item[0] - target_ts_ms),
                                0 if item[0] >= target_ts_ms else 1
                            )
                        )

                    latest_capacity = pick_closest(prod_records)
                    latest_oil_temp = pick_closest(temp_records)
                    latest_power = pick_closest(power_records)

                    defaults = {'machine_name': f'{machine_num}호기'}
                    if latest_capacity is not None:
                        defaults.update(self._capacity_snapshot_fields(defaults['machine_name'], latest_capacity, timezone.now()))
                    if latest_oil_temp is not None:
                        defaults['oil_temperature'] = latest_oil_temp[1]
                    if latest_power is not None:
                        defaults['power_kwh'] = latest_power[1]

                    if len(defaults) == 1:
                        continue

                    InjectionMonitoringRecord.objects.update_or_create(
                        device_code=device_code,
                        timestamp=target_ts.replace(microsecond=0),
                        defaults=defaults
                    )
                    print(f"  - Saved snapshot for {machine_num} at {target_ts}.")

                except Exception as e:
                    print(f"  - Failed to fetch or save snapshot for machine {machine_num} at {target_ts}: {e}")
                    # Do not re-raise here, continue to next snapshot
                    # The outer get_production_matrix will handle overall errors if no data is found

    def get_production_matrix(
        self,
        interval_type: str = '30min',
        columns: int = 13,
        reference_time: Optional[datetime] = None,
        machine_numbers: Optional[List[int]] = None,
        *,
        include_telemetry: bool = True,
    ) -> Dict:
        from injection.models import InjectionReport

        # 1. Trigger the incremental update for all machines. (REMOVED FOR PERFORMANCE)
        # self.update_records_from_mes()

        # 2. Proceed with reading from the DB and building the matrix.
        machine_numbers = sorted({
            int(machine_number)
            for machine_number in (machine_numbers or range(1, 18))
            if 1 <= int(machine_number) <= 17
        })
        if not machine_numbers:
            raise ValueError('At least one valid injection machine is required.')
        cst = pytz.timezone('Asia/Shanghai')
        latest_timestamp = (
            InjectionMonitoringRecord.objects.order_by('-timestamp')
            .values_list('timestamp', flat=True).first()
        )
        latest_time = reference_time or (latest_timestamp.astimezone(cst) if latest_timestamp else datetime.now(cst))
        use_exact_latest = reference_time is None and latest_time.minute % 10 != 0
        time_slots = self._build_time_slots(
            interval_type=interval_type,
            columns=columns,
            reference_time=latest_time,
            use_exact_latest=use_exact_latest,
        )

        cumulative_matrix: Dict[str, List[float]] = {}
        actual_matrix: Dict[str, List[float]] = {}
        temperature_matrix: Dict[str, List[float]] = {}
        power_matrix: Dict[str, List[float]] = {}
        power_usage_matrix: Dict[str, List[float]] = {}
        capacity_observed_matrix: Dict[str, List[bool]] = {}
        capacity_observed_device_matrix: Dict[str, List[set[str]]] = {}
        machine_sources: Dict[str, Dict[str, Any]] = {}
        generated_at = datetime.now(cst)
        current_business_date = (generated_at - timedelta(hours=8)).date()
        historical = reference_time is not None and (
            reference_time.astimezone(cst) - timedelta(hours=8, microseconds=1)
        ).date() < current_business_date

        start_of_first_slot = datetime.fromisoformat(time_slots[0]['time'])
        last_slot = time_slots[-1]
        interval_minutes = last_slot.get('interval_minutes', 60)
        end_of_last_slot = datetime.fromisoformat(last_slot['time']) + timedelta(minutes=interval_minutes)
        slot_starts = [datetime.fromisoformat(slot['time']) for slot in time_slots]
        slot_count = len(time_slots)
        machine_names = [f'{machine_num}호기' for machine_num in machine_numbers]
        capacity_by_slot = {name: {} for name in machine_names}
        telemetry_by_slot = {name: {} for name in machine_names} if include_telemetry else {}
        sample_count = dict.fromkeys(machine_names, 0)
        latest_capacity = dict.fromkeys(machine_names)

        telemetry_fields = ('oil_temperature', 'power_kwh') if include_telemetry else ()
        cycle_fields = ('capacity_source_timestamp', 'capacity_source_value') if not include_telemetry else ()
        cycle_samples = defaultdict(lambda: defaultdict(list))
        cycle_end = min(reference_time or latest_time, generated_at)
        business_boundary = cycle_end - timedelta(microseconds=1) if reference_time else cycle_end
        cycle_day_start = (business_boundary - timedelta(hours=8)).replace(hour=8, minute=0, second=0, microsecond=0)
        cycle_start = max(cycle_day_start, cycle_end - timedelta(hours=1))
        cycle_seed = cycle_start - timedelta(minutes=10)
        db_records = InjectionMonitoringRecord.objects.filter(
            machine_name__in=machine_names,
            timestamp__gte=start_of_first_slot,
            timestamp__lt=end_of_last_slot,
        ).values_list(
            'machine_name', 'device_code', 'timestamp', 'capacity', *telemetry_fields, *cycle_fields,
        ).order_by('machine_name', 'timestamp', 'pk')
        # Keep ordered counter samples and only the final telemetry sample in each slot.
        for machine_name, device_code, timestamp_at, capacity, *telemetry in db_records.iterator(chunk_size=512):
            slot_index = bisect_right(slot_starts, timestamp_at) - 1
            if not 0 <= slot_index < slot_count:
                continue
            if include_telemetry:
                temperature, power = telemetry
                telemetry_by_slot[machine_name][slot_index] = (device_code, temperature, power)
            elif cycle_seed <= timestamp_at <= cycle_end:
                source_stamp, source_value = telemetry
                cycle_samples[machine_name][device_code].append(SimpleNamespace(
                    timestamp=timestamp_at, capacity=capacity,
                    capacity_source_timestamp=source_stamp, capacity_source_value=source_value,
                ))
            if capacity is not None and capacity >= 0:
                capacity_by_slot[machine_name].setdefault(slot_index, []).append((device_code, capacity))
                sample_count[machine_name] += 1
                latest_capacity[machine_name] = timestamp_at

        baseline_queryset = InjectionMonitoringRecord.objects.filter(timestamp__lt=start_of_first_slot)
        # Select at most one valid baseline per machine and requested counter in SQL.
        baseline_ids = Q(pk__in=[])
        counter_fields = ('capacity', 'power_kwh') if include_telemetry else ('capacity',)
        baselines = {field: {} for field in counter_fields}
        for machine_name in machine_names:
            for field in counter_fields:
                latest_baseline = baseline_queryset.filter(
                    machine_name=machine_name,
                    **{f'{field}__isnull': False, f'{field}__gte': 0},
                ).order_by('-timestamp', '-pk').values('pk')[:1]
                baseline_ids |= Q(pk=Subquery(latest_baseline))
        baseline_records = (
            InjectionMonitoringRecord.objects.filter(baseline_ids)
            .order_by('machine_name', '-timestamp', '-pk')
            .values_list('machine_name', 'device_code', *counter_fields)
        )
        for machine_name, device_code, *values in baseline_records:
            for field, value in zip(counter_fields, values, strict=True):
                if value is not None and value >= 0:
                    baselines[field].setdefault(machine_name, (device_code, value))

        for machine_num, machine_name in zip(machine_numbers, machine_names, strict=True):
            machine_key = str(machine_num)
            slot_capacity_values = capacity_by_slot.pop(machine_name)
            observed_slots = [index in slot_capacity_values for index in range(slot_count)]
            latest_capacity_at = latest_capacity[machine_name]
            source_stale = bool(latest_capacity_at and not historical and generated_at - latest_capacity_at > timedelta(minutes=10))
            capacity_observed_matrix[machine_key] = observed_slots
            capacity_observed_device_matrix[machine_key] = [
                {device_code for device_code, _capacity in slot_capacity_values.get(index, ())}
                for index in range(slot_count)
            ]
            machine_sources[machine_key] = {
                'status': 'missing' if latest_capacity_at is None else 'stale' if source_stale else 'ok',
                'latest_capacity_at': latest_capacity_at.isoformat() if latest_capacity_at else None,
                'sample_count': sample_count[machine_name],
                'observed_slot_count': sum(observed_slots),
                'total_slot_count': slot_count,
            }

            cum_row: List[float] = []
            act_row: List[float] = []
            prev_capacity_device_code, prev_confirmed_cum = baselines['capacity'].get(machine_name, (None, None))
            prev_display_cum = prev_confirmed_cum if prev_confirmed_cum is not None else 0.0
            if include_telemetry:
                temp_row: List[float] = []
                power_row: List[float] = []
                power_act_row: List[float] = []
                slot_telemetry = telemetry_by_slot.pop(machine_name)
                prev_power_device_code, prev_confirmed_power = baselines['power_kwh'].get(machine_name, (None, None))
                prev_display_power = prev_confirmed_power if prev_confirmed_power is not None else 0.0

            for slot_index in range(slot_count):
                capacity_values = slot_capacity_values.get(slot_index, ())
                act_val = 0.0
                # Ordered samples retain resets and device changes within a single slot.
                for device_code, capacity in capacity_values:
                    if device_code != prev_capacity_device_code:
                        prev_confirmed_cum = None
                    act_val += calculate_counter_increment(prev_confirmed_cum, capacity)
                    prev_confirmed_cum = capacity
                    prev_capacity_device_code = device_code
                if capacity_values:
                    prev_display_cum = capacity_values[-1][1]
                cum_row.append(round(prev_display_cum, 3))
                act_row.append(round(act_val, 3))

                if include_telemetry:
                    device_code, temperature, power = slot_telemetry.get(slot_index, (None, None, None))
                    power_act_val = 0.0
                    if power is not None and power >= 0:
                        if prev_confirmed_power is not None and device_code == prev_power_device_code and power >= prev_confirmed_power:
                            power_act_val = power - prev_confirmed_power
                        prev_confirmed_power = prev_display_power = power
                        prev_power_device_code = device_code
                    temp_row.append(round(temperature if temperature is not None else 0.0, 3))
                    power_row.append(round(prev_display_power, 3))
                    power_act_row.append(round(power_act_val, 3))

            cumulative_matrix[machine_key] = cum_row
            actual_matrix[machine_key] = act_row
            if include_telemetry:
                temperature_matrix[machine_key] = temp_row
                power_matrix[machine_key] = power_row
                power_usage_matrix[machine_key] = power_act_row

        # --- Machine Info and Final Response ---
        now = datetime.now(cst)
        latest_report_ids = Q(pk__in=[])
        for machine_no in machine_numbers:
            latest_report = (
                InjectionReport.objects.filter(machine_no=machine_no, tonnage__isnull=False)
                .exclude(tonnage='').order_by('-date', '-id').values('pk')[:1]
            )
            latest_report_ids |= Q(pk=Subquery(latest_report))
        tonnage_by_machine = dict(
            InjectionReport.objects.filter(latest_report_ids).order_by().values_list('machine_no', 'tonnage')
        )
        machine_info_map = {}
        for machine_no in machine_numbers:
            default_tonnage_map = {
                1: '850T', 2: '850T', 3: '1300T', 4: '1400T', 5: '1400T', 6: '2500T',
                7: '1300T', 8: '850T', 9: '850T', 10: '650T', 11: '550T', 12: '550T',
                13: '450T', 14: '850T', 15: '650T', 16: '1050T', 17: '1200T'
            }
            tonnage = display_tonnage(
                machine_no,
                tonnage_by_machine.get(machine_no, default_tonnage_map.get(machine_no, f'{machine_no * 50}T')),
            )
            machine_info_map[machine_no] = {
                'name': f'{machine_no}호기',
                'tonnage': tonnage
            }

        machines = [
            {
                'machine_number': num,
                'machine_name': info['name'],
                'tonnage': info['tonnage'],
                'display_name': f"{info['name']} - {info['tonnage']}"
            }
            for num, info in machine_info_map.items() if num in machine_numbers
        ]
        rollup_bucket_minutes = 30
        rollup_provenance = {}
        rollup_slots, rollup_matrix, has_rollups = self._build_bucket_rollup_matrix(
            start_of_first_slot,
            end_of_last_slot,
            machine_numbers,
            actual_matrix,
            time_slots,
            bucket_minutes=rollup_bucket_minutes,
            provenance=rollup_provenance,
            observed_matrix=capacity_observed_matrix,
            observed_device_matrix=capacity_observed_device_matrix,
        )

        cycle_times = {}
        if not include_telemetry:
            from .cycle_time_history import recent_cycle_estimate
            for machine_num, machine_name in zip(machine_numbers, machine_names):
                sources = [records for records in cycle_samples[machine_name].values()
                           if any(row.capacity is not None and row.capacity >= 0 for row in records)]
                records = sources[0] if len(sources) == 1 else []
                result = recent_cycle_estimate(records, cycle_start, cycle_end)
                if len(sources) > 1:
                    result['warnings'].append('ambiguous_device_mapping')
                cycle_times[str(machine_num)] = result

        return {
            'timestamp': now.isoformat(),
            'generated_at': generated_at.isoformat(),
            'source_latest_at': max((row['latest_capacity_at'] for row in machine_sources.values() if row['latest_capacity_at']), default=None),
            'source_window': {'start': start_of_first_slot.isoformat(), 'end': end_of_last_slot.isoformat(), 'timezone': 'Asia/Shanghai'},
            'machine_sources': machine_sources,
            'capacity_observed_matrix': capacity_observed_matrix,
            'counter_policy': 'reset-aware-v1',
            'power_counter_policy': 'nondecreasing-endpoint-v1',
            'stored_rollup_policy': 'unversioned' if rollup_provenance else 'not_used',
            'warnings': ['stored_rollup_counter_policy_unversioned'] if rollup_provenance else [],
            'calculation_basis': {
                'actual_production_matrix': 'Reset-aware positive counter deltas from all observed raw samples in each display slot; first reading without a baseline adds no shots.',
                'power_usage_matrix': 'Existing nondecreasing endpoint differences; the shot-counter reset policy does not apply to energy.',
                'capacity_observed_matrix': 'True when the display slot contains at least one nonnegative capacity sample; not complete sampler coverage or verified run time.',
                'stored_rollups': 'Stored fallback buckets have no formula version. Only complete buckets without raw capacity observations are reused. Previously saved buckets have not been rebuilt and may use the older reset policy.',
            },
            'time_slots': time_slots,
            'rollup_time_slots': rollup_slots,
            'rollup_bucket_minutes': rollup_bucket_minutes,
            'rollup_source': has_rollups,
            'hourly_rollup_time_slots': rollup_slots,
            'interval_type': interval_type,
            'columns': columns,
            'machines': machines,
            'cumulative_production_matrix': cumulative_matrix,
            'actual_production_matrix': actual_matrix,
            'rollup_production_matrix': rollup_matrix,
            'hourly_production_matrix': rollup_matrix,
            'hourly_rollup_source': has_rollups,
            **({
                'oil_temperature_matrix': temperature_matrix,
                'power_kwh_matrix': power_matrix,
                'power_usage_matrix': power_usage_matrix,
            } if include_telemetry else {}),
            **({'cycle_time_estimates': cycle_times} if not include_telemetry else {}),
            'mes_source': True
        }

    def _update_single_hour_snapshot(
        self,
        target_timestamp: datetime,
        progress_callback: Optional[Callable[[int, int, datetime], None]] = None,
    ):
        """
        Helper function to fetch and save the snapshot for a single, specific hour.
        """
        logger = logging.getLogger(__name__)

        # Each snapshot is stored at the exact minute. Search around the target
        # minute because MES record times may drift by a few seconds.
        search_start_time = target_timestamp - timedelta(minutes=1)
        search_end_time = target_timestamp + timedelta(minutes=1)
        target_ts_ms = int(target_timestamp.timestamp() * 1000)

        logger.info(f"=== Starting snapshot update for timestamp: {target_timestamp.isoformat()} ===")
        logger.info(f"Search range: {search_start_time.isoformat()} ~ {search_end_time.isoformat()}")

        machine_numbers = list(range(1, 18))
        total_machines = len(machine_numbers)
        processed_machines = 0
        logger.info("Processing %s machines..." % total_machines)

        for machine_num in machine_numbers:
            device_code = self._map_machine_to_device_code(machine_num)
            machine_name = f'{machine_num}호기'
            logger.info(f"--- Processing machine {machine_num} (device_code: {device_code}) ---")

            try:
                logger.debug(f"Fetching MES data for machine {machine_num}...")
                raw_data = self.get_resource_monitoring_data(
                    device_code=device_code,
                    begin_time=search_start_time,
                    end_time=search_end_time,
                    size=100,
                    max_total_records=500
                )

                data_list = raw_data.get('list', [])
                logger.info(f"Machine {machine_num}: Received {len(data_list)} raw records from MES API")

                if not data_list:
                    logger.warning(f"No data found for machine {machine_num} in range {search_start_time} - {search_end_time}.")
                    continue

                prod_records, temp_records, power_records = self._parse_raw_records(data_list)
                logger.info(f"Machine {machine_num}: Parsed {len(prod_records)} production records, {len(temp_records)} temperature records, and {len(power_records)} power records")

                def pick_closest(records: list[tuple[int, float]]) -> Optional[tuple[int, float]]:
                    if not records:
                        return None
                    return min(
                        records,
                        key=lambda item: (
                            abs(item[0] - target_ts_ms),
                            0 if item[0] >= target_ts_ms else 1
                        )
                    )

                latest_capacity = pick_closest(prod_records)
                latest_oil_temp = pick_closest(temp_records)
                latest_power = pick_closest(power_records)

                if latest_capacity is None and latest_oil_temp is None and latest_power is None:
                    logger.warning(f"No valid production/temperature records found for machine {machine_num}.")
                    continue

                defaults = {'machine_name': machine_name}
                if latest_capacity is not None:
                    defaults.update(self._capacity_snapshot_fields(machine_name, latest_capacity, timezone.now()))
                if latest_oil_temp is not None:
                    defaults['oil_temperature'] = latest_oil_temp[1]
                if latest_power is not None:
                    defaults['power_kwh'] = latest_power[1]

                InjectionMonitoringRecord.objects.update_or_create(
                    device_code=device_code,
                    timestamp=target_timestamp,
                    defaults=defaults
                )
                logger.info(f"鉁?Saved snapshot for machine {machine_num} at {target_timestamp.isoformat()}")

            except Exception as e:
                logger.error(f"Failed to update snapshot for machine {machine_num}: {e}", exc_info=True)
            finally:
                processed_machines += 1
                if progress_callback:
                    progress_callback(processed_machines, total_machines, target_timestamp)

    def update_hourly_snapshot_from_mes(self):
        """
        Fetch and store the latest interval snapshot.
        """
        logger = logging.getLogger(__name__)
        cst = pytz.timezone('Asia/Shanghai')
        now = datetime.now(cst)
        target_timestamp = now.replace(second=0, microsecond=0)

        logger.info(f"=== Interval snapshot update started at {now.isoformat()} ===")
        logger.info(f"Target timestamp: {target_timestamp.isoformat()}")

        lock_token = self._acquire_snapshot_update_lock(lock_timeout_seconds=300)
        if not lock_token:
            logger.warning("Snapshot update skipped because another run is still active.")
            return {
                "status": "skipped",
                "timestamp": now.isoformat(),
                "reason": "snapshot_update_already_running"
            }

        try:
            self._update_single_hour_snapshot(target_timestamp)

            # Count successful records
            records_count = InjectionMonitoringRecord.objects.filter(timestamp=target_timestamp).count()
            logger.info(f"=== Interval snapshot update completed successfully ===")
            logger.info(f"Total records saved: {records_count} / 17 machines")

            snapshot_start = target_timestamp - timedelta(minutes=60)
            # Rewriting a partial first bucket would erase its earlier output.
            # An hour boundary covers complete 5/30/60-minute source buckets.
            rollup_start = self._floor_bucket_start(snapshot_start, 60)
            rollup_end = target_timestamp + timedelta(minutes=1)
            self.upsert_monitoring_rollups(rollup_start, rollup_end, bucket_minutes=5)
            self.upsert_monitoring_rollups(rollup_start, rollup_end, bucket_minutes=30)
            self.upsert_monitoring_rollups(rollup_start, rollup_end, bucket_minutes=60)
            from .cycle_time_history import archive_cycle_time_window
            archive_cycle_time_window(snapshot_start, rollup_end)
            self.compact_monitoring_records(retention_hours=168, hours_to_compact=2)
            return {"status": "completed", "timestamp": now.isoformat(), "records_saved": records_count}

        except Exception as e:
            logger.error(f"=== Interval snapshot update failed ===", exc_info=True)
            return {"status": "failed", "timestamp": now.isoformat(), "error": str(e)}
        finally:
            self._release_snapshot_update_lock(lock_token)

    def _acquire_snapshot_update_lock(self, lock_timeout_seconds: int = 300) -> Optional[str]:
        """
        Prevent overlapping Render/Celery cron executions.

        PostgreSQL advisory locks are preferred because they work across
        separate cron processes and are automatically released if a process
        exits. Local/dev environments fall back to Django cache best-effort.
        """
        logger = logging.getLogger(__name__)
        if connection.vendor == 'postgresql':
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_try_advisory_lock(%s)", [SNAPSHOT_UPDATE_LOCK_KEY])
                    locked = cursor.fetchone()[0]
                return 'postgresql' if locked else None
            except Exception:
                logger.warning("Failed to acquire PostgreSQL advisory lock; falling back to cache lock.", exc_info=True)

        acquired = cache.add(SNAPSHOT_UPDATE_CACHE_LOCK_KEY, '1', timeout=lock_timeout_seconds)
        return 'cache' if acquired else None

    def _release_snapshot_update_lock(self, lock_token: str) -> None:
        logger = logging.getLogger(__name__)
        if lock_token == 'postgresql':
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [SNAPSHOT_UPDATE_LOCK_KEY])
            except Exception:
                logger.warning("Failed to release PostgreSQL advisory lock.", exc_info=True)
            return

        if lock_token == 'cache':
            cache.delete(SNAPSHOT_UPDATE_CACHE_LOCK_KEY)

    def update_recent_hourly_snapshots(
        self,
        hours_to_update: int,
        progress_callback: Optional[Callable[[int, int, datetime], None]] = None,
        step_minutes: int = 2,
    ):
        """
        Backfill recent MES snapshots at the configured monitoring interval.
        """
        logger = logging.getLogger(__name__)
        cst = pytz.timezone('Asia/Shanghai')
        now = datetime.now(cst)
        target_base = now.replace(second=0, microsecond=0)
        floored_minute = (target_base.minute // step_minutes) * step_minutes
        target_base = target_base.replace(minute=floored_minute)

        logger.info(f"Starting update for recent {hours_to_update} hours at {step_minutes}-minute intervals.")

        total_minutes = max(0, hours_to_update) * 60
        target_timestamps = [
            target_base - timedelta(minutes=minutes_back)
            for minutes_back in range(0, total_minutes + 1, max(1, step_minutes))
        ]
        total_machines = 17
        total_steps = len(target_timestamps) * total_machines
        completed_steps = 0

        lock_token = self._acquire_snapshot_update_lock(lock_timeout_seconds=max(600, hours_to_update * 180))
        if not lock_token:
            logger.warning("Recent snapshot update skipped because another run is still active.")
            return {
                "status": "skipped",
                "reason": "snapshot_update_already_running",
                "hours_updated": 0,
            }

        try:
            for target_timestamp in target_timestamps:
                existing_count = InjectionMonitoringRecord.objects.filter(timestamp=target_timestamp).count()
                if existing_count >= total_machines:
                    completed_steps += total_machines
                    if progress_callback:
                        progress_callback(completed_steps, total_steps, target_timestamp)
                    continue

                if progress_callback:
                    def slot_callback(completed, total, slot_time=target_timestamp):
                        progress_callback(completed_steps + completed, total_steps, slot_time)
                else:
                    slot_callback = None

                self._update_single_hour_snapshot(target_timestamp, progress_callback=slot_callback)
                completed_steps += total_machines

            range_start = min(target_timestamps) if target_timestamps else target_base
            range_end = target_base + timedelta(minutes=max(1, step_minutes))
            rollup_start = self._floor_bucket_start(range_start, 60)
            self.upsert_monitoring_rollups(rollup_start, range_end, bucket_minutes=5)
            self.upsert_monitoring_rollups(rollup_start, range_end, bucket_minutes=30)
            self.upsert_monitoring_rollups(rollup_start, range_end, bucket_minutes=60)
            from .cycle_time_history import archive_cycle_time_window
            archive_cycle_time_window(range_start - timedelta(minutes=5), range_end + timedelta(minutes=5))
            self.compact_monitoring_records(retention_hours=168, hours_to_compact=6)
            logger.info(f"Finished update for recent {hours_to_update} hours.")
            return {
                "status": "completed",
                "hours_updated": hours_to_update,
                "step_minutes": step_minutes,
                "slots_checked": len(target_timestamps),
            }
        finally:
            self._release_snapshot_update_lock(lock_token)

    @transaction.atomic
    def compact_monitoring_records(self, retention_hours: int = 168, hours_to_compact: int = 2) -> None:
        """
        Keep detailed snapshots for the last retention_hours and compact older data.
        """
        if hours_to_compact <= 0:
            return

        logger = logging.getLogger(__name__)
        cst = pytz.timezone('Asia/Shanghai')
        now = datetime.now(cst)
        cutoff = now - timedelta(hours=retention_hours)
        compact_before = cutoff.replace(minute=0, second=0, microsecond=0)
        compact_start = compact_before - timedelta(hours=hours_to_compact)

        candidates = InjectionMonitoringRecord.objects.filter(
            timestamp__gte=compact_start,
            timestamp__lt=compact_before
        )
        # Lock only the raw versions being compacted and delete only this ID set.
        # A concurrent backfill insertion must survive until it is archived too.
        candidate_ids = list(candidates.select_for_update().order_by('id').values_list('id', flat=True))
        if not candidate_ids:
            return
        candidates = candidates.filter(id__in=candidate_ids)

        # Fail closed: do not discard raw evidence if the durable C/T archive fails.
        from .cycle_time_history import archive_cycle_time_window
        archive_cycle_time_window(compact_start, compact_before)

        self.upsert_monitoring_rollups(compact_start, compact_before, bucket_minutes=5)
        self.upsert_monitoring_rollups(compact_start, compact_before, bucket_minutes=30)
        self.upsert_monitoring_rollups(compact_start, compact_before, bucket_minutes=60)

        grouped_hours = candidates.annotate(hour=TruncHour('timestamp')).values('device_code', 'hour').distinct()

        deleted_total = 0
        for entry in grouped_hours:
            hour_start = entry['hour']
            if hour_start is None:
                continue
            hour_end = hour_start + timedelta(hours=1)
            hour_qs = candidates.filter(
                device_code=entry['device_code'],
                timestamp__gte=hour_start,
                timestamp__lt=hour_end
            ).order_by('-timestamp')
            latest = hour_qs.first()
            if not latest:
                continue
            deleted_count, _ = hour_qs.exclude(id=latest.id).delete()
            deleted_total += deleted_count

        if deleted_total:
            logger.info(
                "Compacted monitoring records after rollup creation for %s~%s (deleted %s rows).",
                compact_start.isoformat(),
                compact_before.isoformat(),
                deleted_total
            )


# 靹滊箘鞀?鞚胳姢韯挫姢
mes_service = MESResourceService()
ce = MESResourceService()

mes_service = MESResourceService()
