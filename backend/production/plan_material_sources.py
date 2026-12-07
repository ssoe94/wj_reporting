"""Explicit, bounded MES reads saved per Part for proposal-only defaults.

Ordinary context reads use ``cached_source_payload`` and never call MES. A
refresh stores only normalized recipe fields; it cannot confirm a material or
replace the fresh BOM/master checks required when a user approves it.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone as datetime_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import connection
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from .mes_execution_contract import mes_id
from .models import PlanMaterialSourceSnapshot
from .plan_bom import (BOM_DETAIL, BOM_LIST, MATERIAL_LIST, MAX_INPUTS,
                       ROUTE_DETAIL, read_bom)

WO_LIST = '/med/open/v2/work_order/base/_list'
INPUT_DETAIL = '/med/open/v2/work_order/input_material/_detail'
SOURCE_TTL = timedelta(seconds=600)
READ_PATHS = frozenset({WO_LIST, INPUT_DETAIL, BOM_LIST, BOM_DETAIL,
                        ROUTE_DETAIL, MATERIAL_LIST})
_SHANGHAI = ZoneInfo('Asia/Shanghai')


class MaterialSourceReader:
    """Keep this narrower than the service transport's create/dispatch routes."""

    def __init__(self, actor_id):
        from .plan_service_transport import PlanMesServiceTransport
        self.transport = PlanMesServiceTransport(actor_id=actor_id)

    def post(self, path, payload):
        if path not in READ_PATHS:
            raise ValidationError('material_source_route_not_supported')
        return self.transport._post(path, payload, write=False)


def _fresh(snapshot, now):
    stamp = getattr(snapshot, 'refreshed_at', None)
    return (stamp is not None and timezone.is_aware(stamp)
            and timedelta(0) <= now - stamp < SOURCE_TTL)


def cached_source_payload(snapshot, now=None):
    """Project a stored snapshot without reads, writes, or provider access."""
    now = now or timezone.now()
    source = getattr(snapshot, 'payload', None)
    source = source if isinstance(source, dict) else {}
    warnings = {warning for warning in source.get('warnings', [])
                if isinstance(warning, str)}
    if not _fresh(snapshot, now):
        warnings.add('material_source_refresh_required')
    stamp = getattr(snapshot, 'refreshed_at', None)
    return {
        'bom_source': deepcopy(source.get('bom_source')),
        'mes_history': deepcopy(source.get('mes_history')),
        'warnings': sorted(warnings),
        'refreshed_at': stamp.isoformat() if stamp is not None else None,
    }


def _read(reader, path, payload):
    body = reader.post(path, payload)
    if not isinstance(body, dict) or type(body.get('code')) is not int or body['code'] != 200:
        raise ValueError()
    check = body.get('needCheck')
    permission = body.get('fieldPermission')
    if (check is not None and (type(check) is not int or check != 0)
            or permission is not None and (not isinstance(permission, dict)
                or permission.get('noAccess', []) != [])):
        raise ValueError()
    return body.get('data')


def _identifier(value):
    if type(value) not in (str, int):
        raise ValueError()
    return str(mes_id(value))


def _text(value, *, optional=False, maximum=255):
    if optional and (value is None or value == ''):
        return ''
    if (not isinstance(value, str) or not value.strip() or value.strip() == '-'
            or len(value) > maximum):
        raise ValueError()
    return value.strip()


def _quantity(value, *, positive=False):
    from .plan_workflow import decimal_text
    result = decimal_text(value)
    if positive and Decimal(result) <= 0:
        raise ValueError()
    return result


def _created_at(value):
    # Official createdAt is an epoch millisecond value. Also accept an explicit
    # timezone ISO value, never server-local/naive dates or binary float stamps.
    if type(value) is int or type(value) is str and value.isascii() and value.isdigit():
        milliseconds = int(value)
        stamp = datetime(1970, 1, 1, tzinfo=datetime_timezone.utc) + timedelta(milliseconds=milliseconds)
    elif type(value) is str:
        stamp = parse_datetime(value)
    else:
        raise ValueError()
    if stamp is None or timezone.is_naive(stamp) or not 2000 <= stamp.year <= 2100:
        raise ValueError()
    return stamp


def _latest_order(data, part_no):
    if (not isinstance(data, dict) or type(data.get('page')) is not int or data['page'] != 1
            or type(data.get('total')) is not int or not 0 <= data['total'] <= 100
            or not isinstance(data.get('list'), list) or len(data['list']) != data['total']):
        raise ValueError()
    rows, identities = [], set()
    for row in data['list']:
        if not isinstance(row, dict):
            raise ValueError()
        identity = _identifier(row.get('workOrderId'))
        material = row.get('materialInfo')
        base = material.get('baseInfo') if isinstance(material, dict) else None
        if (identity in identities or not isinstance(base, dict)
                or base.get('code') != part_no):
            raise ValueError()
        identities.add(identity)
        rows.append({
            'id': identity,
            'code': _text(row.get('workOrderCode'), maximum=100),
            'created_at': _created_at(row.get('createdAt')),
            'resource_code': _text(row.get('resourceCode'), optional=True),
        })
    return max(rows, key=lambda row: (row['created_at'], int(row['id']))) if rows else None


def _history(data, order):
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_INPUTS:
        raise ValueError()
    inputs, sequences, usage_verified = [], set(), True
    for row in data:
        if not isinstance(row, dict):
            raise ValueError()
        seq = row.get('seq')
        if type(seq) is not int or seq < 0 or seq in sequences:
            raise ValueError()
        sequences.add(seq)
        material = row.get('material')
        base = material.get('baseInfo') if isinstance(material, dict) else None
        if not isinstance(base, dict):
            raise ValueError()
        item = {
            'seq': seq,
            **({'category_code': material['category'].get('code')}
               if isinstance(material.get('category'), dict) else {}),
            'material_id': _identifier(base.get('id')),
            'material_code': _text(base.get('code')),
            'material_name': _text(base.get('name'), optional=True),
            'material_version': _text(base.get('version'), optional=True),
            'unit_id': _identifier(row.get('unitId')),
            'unit_name': _text(row.get('unitName')),
            'numerator': _quantity(row.get('inputAmountNumerator'), positive=True),
            'denominator': _quantity(row.get('inputAmountDenominator'), positive=True),
        }
        # The configured ratio is not the quantity actually fed into this order.
        # An absent/invalid/zero feed quantity preserves a reviewable candidate,
        # while preventing bulk approval from claiming prior material usage.
        try:
            actual = _quantity(row.get('inputAmount'))
        except (ValidationError, ValueError, TypeError):
            actual = None
        item['actual_used_quantity'] = actual
        item['usage_verified'] = actual is not None and Decimal(actual) > 0
        usage_verified = usage_verified and item['usage_verified']
        inputs.append(item)
    return {
        'inputs': sorted(inputs, key=lambda row: row['seq']),
        'work_order_code': order['code'],
        'date': order['created_at'].astimezone(_SHANGHAI).date().isoformat(),
        'resource_code': order['resource_code'],
        'usage_verified': usage_verified,
    }


def refresh_part_source(plan, actor_id, force=False, reader=None):
    """Explicit refresh only: bounded provider reads precede the short DB save."""
    plan_type = plan.get('plan_type') if isinstance(plan, dict) else plan.plan_type
    part_no = plan.get('part_no') if isinstance(plan, dict) else plan.part_no
    if (plan_type not in ('injection', 'machining') or type(actor_id) is not int
            or actor_id < 1 or type(force) is not bool):
        raise ValidationError('material_source_configuration_required')
    try:
        part_no = _text(part_no, maximum=100)
    except ValueError:
        raise ValidationError('material_source_part_required') from None
    snapshot = PlanMaterialSourceSnapshot.objects.filter(plan_type=plan_type, part_no=part_no).first()
    if not force and _fresh(snapshot, timezone.now()):
        return snapshot
    if connection.in_atomic_block:
        raise ValidationError('material_source_refresh_requires_no_transaction')
    warnings, bom_source, history = set(), None, None
    try:
        reader = reader or MaterialSourceReader(actor_id)
    except Exception:
        warnings.add('material_source_refresh_failed')
    if reader is not None:
        try:
            current_bom = read_bom(part_no, actor_id, reader=reader)
            if current_bom['setup']['process_code'] != {'injection': 'ZS', 'machining': 'JG'}[plan_type]:
                warnings.add('material_source_process_mismatch')
            else:
                bom_source = current_bom
        except Exception:
            warnings.add('material_source_refresh_failed')
        try:
            data = _read(reader, WO_LIST, {'mainOutputMaterialCode': part_no, 'page': 1, 'size': 100})
        except Exception:
            warnings.add('material_source_refresh_failed')
        else:
            try:
                order = _latest_order(data, part_no)
            except Exception:
                warnings.add('mes_history_incomplete')
            else:
                if order is not None:
                    try:
                        detail = _read(reader, INPUT_DETAIL, {
                            'workOrderCode': order['code'], 'workOrderId': mes_id(order['id']),
                            'warehouseFlag': False,
                        })
                        history = _history(detail, order)
                    except Exception:
                        warnings.add('mes_history_incomplete')
                    else:
                        if not history['usage_verified']:
                            warnings.add('mes_material_usage_unverified')
    payload = {'bom_source': bom_source, 'mes_history': history, 'warnings': sorted(warnings)}
    snapshot, _ = PlanMaterialSourceSnapshot.objects.update_or_create(
        plan_type=plan_type, part_no=part_no, defaults={'payload': payload})
    return snapshot
