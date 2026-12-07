"""Pure material suggestions from stored, bounded evidence; never approval authority.

Current BOM rows own row identity, fixed inputs and feeding controls. Earlier
confirmations and work orders may propose only the replaceable raw-material
codes and exact per-piece ratios. The caller still validates the fresh BOM and
material masters before saving any approval.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation, localcontext
import hashlib
import json

from .plan_bom import MAX_INPUTS, RAW_CATEGORY
from .plan_service_contract import approved_quality_states


class _InvalidProposal(ValueError):
    pass


def _number(value, *, positive=False):
    # Same value and precision bounds as plan_workflow.decimal_text, without
    # importing its ORM boundary or converting a binary float to exact data.
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise _InvalidProposal()
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise _InvalidProposal() from None
    if (not result.is_finite() or result < 0 or result > Decimal('1000000000000000')
            or result.as_tuple().exponent < -10 or positive and result <= 0):
        raise _InvalidProposal()
    return result


def _decimal_text(value):
    if value == 0:
        return '0'
    return format(value.normalize(), 'f')


def _ratio(row):
    if not isinstance(row, dict):
        raise _InvalidProposal()
    numerator = _number(row.get('numerator'), positive=True)
    denominator = _number(row.get('denominator'), positive=True)
    with localcontext() as context:
        context.prec = 100
        return numerator / denominator


def _identity(value):
    return str(value) if type(value) in (str, int) and str(value) else None


def _seq(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def _source(kind, evidence, machine_name):
    result = {'kind': kind}
    if kind == 'bom':
        return result
    for key in ('date', 'actor_name', 'work_order_code'):
        value = evidence.get(key)
        if isinstance(value, str) and value:
            result[key] = value[:200]
    result['same_machine'] = evidence.get('machine_name', evidence.get('resource_code')) == machine_name
    return result


def is_raw(row):
    return row.get('replaceable') is True and row.get('category_code') == RAW_CATEGORY


def _candidate_rows(original, evidence, provenance):
    """Old full recipes and new selected recipes both yield raw candidates.

    Category evidence (or an exact old BOM row identity) is required. Fixed rows
    are never copied from history; current BOM controls always win.
    """
    raw = [row for row in original if is_raw(row)]
    rows = evidence.get('inputs')
    if not raw or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_INPUTS:
        raise _InvalidProposal()
    candidates, seen = [], set()
    for earlier in rows:
        if not isinstance(earlier, dict):
            raise _InvalidProposal()
        matching = next((row for row in raw if row['material_code'] == earlier.get('material_code')), None)
        old_row = next((row for row in original if
            _identity(earlier.get('source_row_id')) == _identity(row.get('source_row_id'))), None)
        if old_row is None:
            old_row = next((row for row in original if _seq(earlier.get('seq')) is not None
                            and _seq(earlier.get('seq')) == _seq(row.get('seq'))), None)
        category = earlier.get('category_code')
        if category != RAW_CATEGORY and not (category is None and (matching or old_row and is_raw(old_row))):
            continue
        base = matching or raw[0]
        if (_identity(earlier.get('material_id')) is None
                or not isinstance(earlier.get('material_code'), str) or not earlier['material_code'].strip()
                or _identity(earlier.get('unit_id')) != _identity(base.get('unit_id'))
                or earlier.get('unit_name') != base.get('unit_name')):
            raise _InvalidProposal()
        identity = _identity(earlier['material_id'])
        if identity in seen:
            raise _InvalidProposal()
        seen.add(identity)
        numerator = _decimal_text(_ratio(earlier))
        _number(numerator, positive=True)
        if _number(base['denominator'], positive=True) != 1:
            raise _InvalidProposal()
        row = deepcopy(base)
        for key in ('material_id', 'material_code', 'material_name', 'material_version'):
            row[key] = earlier.get(key, '')
        # A BOM member retains its own current identity and controls.
        if matching:
            for key in ('material_id', 'material_code', 'material_name', 'material_version'):
                row[key] = matching[key]
        row['numerator'] = numerator
        if isinstance(row.get('feeding_control'), dict):
            row['feeding_control']['inputAmountNumerator'] = numerator
        row['source'] = deepcopy(provenance)
        candidates.append(row)
    if not candidates:
        raise _InvalidProposal()
    return candidates


def material_choices(original, previous, mes_history, machine_name):
    raw = [row for row in original if is_raw(row)]
    options = []
    for rank, row in enumerate(raw, 1):
        source = {'kind': 'bom', 'bom_rank': rank}
        options.append({**deepcopy(row), 'source': source, 'sources': [source]})
    histories, warnings = {}, set()
    for kind, evidence in (('wj_confirmation', previous), ('mes_work_order', mes_history)):
        if not isinstance(evidence, dict) or not raw:
            continue
        provenance = _source(kind, evidence, machine_name)
        try:
            candidates = _candidate_rows(original, evidence, provenance)
        except _InvalidProposal:
            warnings.add('material_default_unmapped')
            continue
        histories[kind] = candidates
        for row in candidates:
            existing = next((item for item in options if item['material_id'] == row['material_id']), None)
            if existing:
                existing['sources'].append(deepcopy(provenance))
            else:
                options.append({**deepcopy(row), 'sources': [deepcopy(provenance)]})
    preferred = histories.get('wj_confirmation') if previous and previous.get('machine_name') == machine_name else None
    preferred = preferred or histories.get('mes_work_order') or raw[:1]
    # Historic blends remain selectable, but a recipe with >3 raws is never
    # silently carried forward as a valid confirmation.
    if len(preferred) > 3:
        warnings.add('material_choice_required')
        preferred = raw[:1]
    chosen = {row['material_id']: row for row in preferred}
    for option in options:
        option['recommended'] = option['material_id'] in chosen
        if option['recommended']:
            selected = chosen[option['material_id']]
            option['numerator'] = selected['numerator']
            option['source'] = deepcopy(selected.get('source', {'kind': 'bom'}))
    inputs = [deepcopy(row) for row in original if not is_raw(row)] + [deepcopy(row) for row in preferred]
    for row in inputs:
        row.setdefault('source', {'kind': 'bom'})
    inputs.sort(key=lambda row: (row['seq'], row['material_code']))
    return options, inputs, warnings


def _hash_proposal(plan, proposal, catalog):
    plan_identity = {key: plan.get(key) for key in
                     ('uid', 'version', 'plan_date', 'plan_type', 'machine_name', 'part_no', 'sequence')}
    try:
        plan_identity['planned_quantity'] = _decimal_text(_number(plan.get('planned_quantity')))
    except _InvalidProposal:
        plan_identity['planned_quantity'] = 'invalid'
    fields = ('source_row_id', 'seq', 'material_id', 'material_code', 'material_version',
              'unit_id', 'unit_name', 'numerator', 'denominator', 'feeding_control')
    evidence = {
        'plan': plan_identity,
        'bom': {key: (proposal['bom_source'] or {}).get(key) for key in ('id', 'hash', 'version', 'part_no')},
        'inputs': [{key: row.get(key) for key in fields} for row in proposal['inputs']],
        'source': {key: value for key, value in proposal['source'].items() if key != 'actor_name'},
        'resource_code': proposal['resource_code'], 'warnings': proposal['warnings'],
        'options': [{key: row.get(key) for key in fields} for row in proposal['material_options']],
        'batch_eligible': proposal['can_batch_approve'],
    }
    raw = json.dumps(evidence, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def build_proposal(*, plan, bom_source, mes_history, previous, catalog, refreshed_at, source_warnings=()):
    """Return an editable proposal plus server-side batch-confirmation eligibility."""
    warnings = set(value for value in source_warnings if isinstance(value, str) and value)
    part = plan.get('part_no')
    if not isinstance(part, str) or not part.strip():
        warnings.add('missing_part')
    original = bom_source.get('inputs') if isinstance(bom_source, dict) else None
    valid_bom = (isinstance(original, list) and 1 <= len(original) <= MAX_INPUTS
                 and all(isinstance(row, dict) for row in original)
                 and bom_source.get('part_no') == part and bool(bom_source.get('hash')))
    if valid_bom:
        try:
            for row in original:
                _ratio(row)
            ids = [_identity(row.get('source_row_id')) for row in original]
            valid_bom = (None not in ids and len(set(ids)) == len(ids)
                         and all(_identity(row.get('material_id')) is not None
                                 and _identity(row.get('unit_id')) is not None
                                 and isinstance(row.get('unit_name'), str) and row['unit_name'].strip()
                                 and isinstance(row.get('material_code'), str) and row['material_code'].strip()
                                 for row in original))
        except (KeyError, _InvalidProposal):
            valid_bom = False
    if not valid_bom:
        warnings.add('bom_missing')
        original, bom_source = [], None

    options, inputs, choice_warnings = material_choices(original, previous, mes_history, plan.get('machine_name'))
    warnings.update(choice_warnings)
    selected_raw = [row for row in inputs if is_raw(row)]
    source = selected_raw[0].get('source', {'kind': 'bom'}) if selected_raw else {'kind': 'bom'}
    previous_same_bom = bool(previous and previous.get('machine_name') == plan.get('machine_name')
                             and previous.get('bom_hash') == (bom_source or {}).get('hash')
                             and source.get('kind') == 'wj_confirmation')
    if len(options) > 1 and not previous_same_bom:
        warnings.add('material_choice_required')

    try:
        quantity = _number(plan.get('planned_quantity'))
    except _InvalidProposal:
        quantity = None
        warnings.add('plan_quantity_review')
    for row in inputs:
        row['required_quantity'] = None
        if quantity is not None:
            try:
                with localcontext() as context:
                    context.prec = 100
                    required = _decimal_text(quantity * _number(row.get('numerator'), positive=True)
                                             / _number(row.get('denominator'), positive=True))
                _number(required)
                row['required_quantity'] = required
            except _InvalidProposal:
                warnings.add('plan_quantity_review')
        control = row.get('feeding_control')
        if not isinstance(control, dict) or approved_quality_states(control.get('inputQcState')) != [1, 2]:
            warnings.add('input_quality_default_unverified')
    proposal = {
        'bom_source': deepcopy(bom_source), 'inputs': inputs, 'material_options': options,
        'resource_code': plan.get('machine_name', ''), 'source': source,
        'warnings': sorted(warnings), 'can_batch_approve': bool(valid_bom and not warnings),
        'refreshed_at': refreshed_at,
    }
    proposal['proposal_hash'] = _hash_proposal(plan, proposal, catalog)
    return proposal
