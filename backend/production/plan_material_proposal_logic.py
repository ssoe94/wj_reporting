"""Pure material suggestions from stored, bounded evidence; never approval authority.

Current BOM rows own row identity, fixed inputs and feeding controls. Earlier
confirmations and work orders may propose only the replaceable raw-material
codes and exact per-piece ratios. The caller still validates the fresh BOM and
material masters before saving any approval.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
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


def _inventory_options(catalog, code, unit_id, unit_name):
    materials = catalog.get('materials') if isinstance(catalog, dict) else None
    return [row for row in materials if isinstance(row, dict)
            and row.get('selectable') is True and row.get('material_code') == code
            and _identity(row.get('unit_id')) == _identity(unit_id)
            and row.get('unit_name') == unit_name] if isinstance(materials, list) else []


def _map_rows(original, candidate):
    rows = candidate.get('inputs')
    if (not isinstance(rows, list) or len(rows) != len(original)
            or not all(isinstance(row, dict) for row in rows)):
        raise _InvalidProposal()
    mapped, used = [], set()
    for source in original:
        source_id = _identity(source.get('source_row_id'))
        matches = [(index, row) for index, row in enumerate(rows)
                   if source_id is not None and _identity(row.get('source_row_id')) == source_id]
        if not matches:
            sequence = _seq(source.get('seq'))
            matches = [(index, row) for index, row in enumerate(rows)
                       if sequence is not None and _seq(row.get('seq')) == sequence]
        if len(matches) != 1 or matches[0][0] in used:
            raise _InvalidProposal()
        index, row = matches[0]
        used.add(index)
        if (not isinstance(row.get('material_code'), str) or not row['material_code'].strip()
                or _identity(row.get('unit_id')) != _identity(source.get('unit_id'))
                or row.get('unit_name') != source.get('unit_name')):
            raise _InvalidProposal()
        _ratio(row)
        mapped.append(row)
    return mapped


def _fingerprint(rows):
    # Rational equality avoids treating 1/3 and 2/6 as different recipes.
    result = []
    for row in rows:
        numerator = _number(row.get('numerator'), positive=True)
        denominator = _number(row.get('denominator'), positive=True)
        ratio = Fraction(numerator) / Fraction(denominator)
        n, d = ratio.numerator, ratio.denominator
        result.append((row['material_code'], n, d, _identity(row.get('unit_id'))))
    return tuple(result)


def _propose_inputs(original, mapped, source, catalog):
    result = deepcopy(original)
    for row, earlier in zip(result, mapped):
        row['source'] = {'kind': 'bom'}
        if row.get('replaceable') is not True or row.get('category_code') != RAW_CATEGORY:
            continue
        # Existing resolve_inputs supports editable raw-material ratios only /1.
        if _number(row.get('denominator'), positive=True) != 1:
            raise _InvalidProposal()
        with localcontext() as context:
            context.prec = 100
            numerator = _ratio(earlier)
            numerator_text = _decimal_text(numerator)
        _number(numerator_text, positive=True)
        code = earlier['material_code']
        if code != row['material_code']:
            # History supplies display data only. Current inventory identity is
            # preferred when available; fresh master validation remains mandatory.
            options = _inventory_options(catalog, code, row.get('unit_id'), row.get('unit_name'))
            identities = {_identity(item.get('material_id')) for item in options}
            metadata = options[0] if options and len(identities) == 1 and None not in identities else earlier
            for key in ('material_id', 'material_code', 'material_name', 'material_version'):
                row[key] = metadata.get(key, '' if key != 'material_code' else code)
            row['material_code'] = code
        row['numerator'] = numerator_text
        if isinstance(row.get('feeding_control'), dict):
            row['feeding_control']['inputAmountNumerator'] = numerator_text
        row['source'] = deepcopy(source)
    if len({row['material_code'] for row in result}) != len(result):
        raise _InvalidProposal()
    return result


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
        'catalog_id': catalog.get('dataset_id') if isinstance(catalog, dict) else None,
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
            _fingerprint(original)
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

    source = {'kind': 'bom'}
    inputs = [{**deepcopy(row), 'source': {'kind': 'bom'}} for row in original]
    candidates = [(kind, evidence) for kind, evidence in
                  (('wj_confirmation', previous), ('mes_work_order', mes_history))
                  if isinstance(evidence, dict)]
    mapped_candidates = []
    for kind, evidence in candidates:
        try:
            mapped = _map_rows(original, evidence) if original else None
            if mapped is None:
                raise _InvalidProposal()
            mapped_candidates.append((kind, evidence, mapped))
        except _InvalidProposal:
            mapped_candidates.append((kind, evidence, None))
            warnings.add('material_default_unmapped')

    if original:
        fingerprints = {_fingerprint(original)}
        fingerprints.update(_fingerprint(mapped) for _, _, mapped in mapped_candidates if mapped is not None)
        if len(fingerprints) > 1:
            warnings.add('material_source_conflict')
        if mapped_candidates:
            kind, evidence, mapped = mapped_candidates[0]
            if mapped is not None:
                candidate_source = _source(kind, evidence, plan.get('machine_name'))
                try:
                    inputs = _propose_inputs(original, mapped, candidate_source, catalog)
                    source = candidate_source
                except _InvalidProposal:
                    warnings.add('material_default_unmapped')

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
        options = _inventory_options(catalog, row.get('material_code'), row.get('unit_id'), row.get('unit_name'))
        if not options or not any(_identity(option.get('material_id')) == _identity(row.get('material_id'))
                                  for option in options):
            warnings.add('material_not_in_inventory')
        control = row.get('feeding_control')
        if not isinstance(control, dict) or approved_quality_states(control.get('inputQcState')) != [1, 2]:
            warnings.add('input_quality_default_unverified')
    proposal = {
        'bom_source': deepcopy(bom_source), 'inputs': inputs,
        'resource_code': plan.get('machine_name', ''), 'source': source,
        'warnings': sorted(warnings), 'can_batch_approve': bool(valid_bom and not warnings),
        'refreshed_at': refreshed_at,
    }
    proposal['proposal_hash'] = _hash_proposal(plan, proposal, catalog)
    return proposal
