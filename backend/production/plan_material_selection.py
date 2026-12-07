"""Candidate-bound material confirmation and bounded, read-only exception search."""
from copy import deepcopy

from django.core import signing
from rest_framework.exceptions import ValidationError

from .plan_bom import (BomReader, MATERIAL_LIST, RAW_CATEGORY, _category, _material,
                       _read, _unit)
from .plan_material_proposal_logic import is_raw

SEARCH_SALT = 'production.plan-material-search.v1'
SEARCH_MAX_AGE = 900
SEARCH_LIMIT = 20


def _token_context(plan, source, actor_id):
    return {'actor_id': actor_id, 'plan_id': plan.pk, 'uid': str(plan.work_uid),
            'version': plan.work_version, 'bom_hash': source['hash']}


def material_options(plan, source, context):
    proposal = context.proposal(plan)
    if (proposal.get('bom_source') or {}).get('hash') == source['hash']:
        return proposal['material_options']
    # A current full BOM alone is sufficient for an individual confirmation.
    # History based on a different recipe cannot grant replacement authority.
    return [row for row in source['inputs'] if is_raw(row)]


def validate_selection(plan, source, inputs, options, actor_id):
    """Return narrow resolver inputs, audit reasons and expected master IDs."""
    if not isinstance(inputs, list):
        raise ValidationError('mes_bom_input_set')
    raw = [row for row in source['inputs'] if is_raw(row)]
    raw_ids = {row['source_row_id'] for row in raw}
    allowed = {(row['source_row_id'], row['material_code']): row for row in options}
    clean, reasons, identities = [], {}, {}
    for item in inputs:
        if not isinstance(item, dict) or set(item) - {
                'source_row_id', 'material_code', 'numerator', 'external_reason', 'search_token'}:
            raise ValidationError('mes_bom_input_fields')
        row_id, code = item.get('source_row_id'), item.get('material_code')
        if not isinstance(row_id, str) or not isinstance(code, str):
            raise ValidationError('mes_bom_input_fields')
        if row_id in raw_ids:
            option = allowed.get((row_id, code))
            if option is None:
                reason, token = item.get('external_reason'), item.get('search_token')
                if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
                    raise ValidationError('mes_bom_external_reason_required')
                try:
                    proof = signing.loads(token, salt=SEARCH_SALT, max_age=SEARCH_MAX_AGE)
                except (signing.BadSignature, TypeError, ValueError):
                    raise ValidationError('mes_bom_search_required') from None
                expected = _token_context(plan, source, actor_id)
                if (not isinstance(proof, dict) or any(proof.get(k) != v for k, v in expected.items())
                        or proof.get('material_code') != code or not raw or row_id != raw[0]['source_row_id']):
                    raise ValidationError('mes_bom_search_required')
                identities[code] = proof['material_id']
                reasons[code] = reason.strip()
            else:
                identities[code] = option['material_id']
        elif 'external_reason' in item or 'search_token' in item:
            raise ValidationError('mes_bom_fixed_input_changed')
        clean.append({key: item[key] for key in ('source_row_id', 'material_code', 'numerator') if key in item})
    return clean, reasons, identities


def bind_selection_audit(inputs, reasons, identities):
    for row in inputs:
        if row['material_code'] in identities and row['material_id'] != identities[row['material_code']]:
            raise ValidationError('mes_bom_material_identity')
        if row['material_code'] in reasons:
            row['external_reason'] = reasons[row['material_code']]
    return inputs


def search_materials(plan, source, code, actor_id, *, reader=None):
    """Search stored codes, then verify at most 20 against MES material masters.

    The only known provider contract is exact _list_by_codes. Stored inventory
    supplies bounded code suggestions, not approval authority; an exact typed
    code is always included, even when absent from that inventory dataset.
    """
    if not isinstance(code, str) or not 2 <= len(code.strip()) <= 255:
        raise ValidationError('material_search_code_required')
    raw = [row for row in source['inputs'] if is_raw(row)]
    if not raw:
        return []
    code = code.strip()
    slot = raw[0]
    from inventory.models import RawMaterialMESDataset
    dataset = RawMaterialMESDataset.objects.filter(kind='inventory').first()
    codes = {code}
    if dataset and isinstance(dataset.payload, list):
        for row in dataset.payload:
            material = row.get('material') if isinstance(row, dict) else None
            candidate = material.get('code') if isinstance(material, dict) else None
            if isinstance(candidate, str) and code.casefold() in candidate.casefold() and 0 < len(candidate) <= 255:
                codes.add(candidate)
                if len(codes) == SEARCH_LIMIT:
                    break
    reader = reader if reader is not None else BomReader(actor_id)
    data = _read(reader, MATERIAL_LIST, {'codes': sorted(codes), 'queryFieldList': [1, 4]})
    if not isinstance(data, list) or len(data) > SEARCH_LIMIT:
        raise ValidationError('mes_bom_search_shape')
    results, seen = [], set()
    for item in data:
        try:
            material, base, identity, result_code = _material(item)
            if result_code not in codes or identity in seen or _category(material)[0] != RAW_CATEGORY:
                continue
            _unit(material, slot['unit_id'], slot['unit_name'])
        except ValidationError:
            continue
        seen.add(identity)
        result = {**deepcopy(slot), 'material_id': identity, 'material_code': result_code,
                  'material_name': base.get('name', ''), 'material_version': material.get('version') or '',
                  'source': {'kind': 'search'}, 'sources': [{'kind': 'search'}], 'recommended': False}
        result['search_token'] = signing.dumps({**_token_context(plan, source, actor_id),
            'material_id': identity, 'material_code': result_code}, salt=SEARCH_SALT)
        results.append(result)
    return results
