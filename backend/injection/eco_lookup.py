"""Read-only ECO part search and stock for the currently effective injection spec."""

from collections.abc import Iterable
from zoneinfo import ZoneInfo

from django.db.models import Case, F, Q, When, Window
from django.db.models.functions import Rank, RowNumber, Trim, Upper
from django.utils import timezone

from .models import EcoPartSpec, InventorySnapshot, PartSpec

PAGE_SIZE = 30
SHANGHAI = ZoneInfo("Asia/Shanghai")


def normalize_part(value: str) -> str:
    return value.strip().upper()


def _current_specs(numbers, today):
    # Keep all ties so legacy variants (e.g. surrounding spaces) never resolve
    # to an arbitrary spec simply because it happens to have a higher ID.
    candidates = (
        PartSpec.objects.annotate(number=Upper(Trim("part_no")))
        .filter(number__in=numbers, valid_from__lte=today)
        .annotate(rank=Window(Rank(), partition_by="number", order_by=F("valid_from").desc()))
        .filter(rank=1)
        .order_by()
        .values_list("number", "pk", "valid_from")
    )
    specs = {}
    for number, pk, valid_from in candidates:
        specs[number] = None if number in specs else (pk, valid_from)
    return specs


def part_options(parts: Iterable[EcoPartSpec]) -> list[dict]:
    parts = list(parts)
    numbers = {normalize_part(part.part_no) for part in parts}
    numbers.discard("")
    now = timezone.now()
    specs = _current_specs(numbers, now.astimezone(SHANGHAI).date())
    snapshots = (
        InventorySnapshot.objects.filter(
            part_spec_id__in=[spec[0] for spec in specs.values() if spec], collected_at__lte=now
        )
        .annotate(rank=Window(
            RowNumber(), partition_by="part_spec_id", order_by=[F("collected_at").desc(), F("pk").desc()]
        ))
        .filter(rank=1)
        .order_by()
    )
    latest = {snapshot.part_spec_id: snapshot for snapshot in snapshots}

    results = []
    for part in parts:
        number = normalize_part(part.part_no)
        spec_id, start = specs.get(number) or (None, None)
        snapshot = latest.get(spec_id)
        results.append({
            "id": part.pk,
            "part_no": number,
            "description": part.description,
            "model_code": part.model_code,
            "part_spec_id": spec_id,
            "valid_from": start,
            "stock_state": "ok" if snapshot else ("missing" if spec_id else "unlinked"),
            "stock_qty": snapshot.qty if snapshot else None,
            "stock_at": snapshot.collected_at if snapshot else None,
        })
    return results


def search_parts(query: str, page: int) -> dict:
    key = normalize_part(query)
    parts = EcoPartSpec.objects.annotate(number=Upper(Trim("part_no")))
    if key:
        parts = parts.filter(
            Q(number__contains=key) | Q(model_code__icontains=key) | Q(description__icontains=key)
        ).annotate(priority=Case(
            When(number=key, then=0),
            When(number__startswith=key, then=1),
            When(number__contains=key, then=2),
            When(model_code__icontains=key, then=3),
            default=4,
        )).order_by("priority", "number", "pk")
    else:
        parts = parts.order_by("number", "pk")
    count = parts.count()
    offset = (page - 1) * PAGE_SIZE
    return {
        "results": part_options(parts[offset:offset + PAGE_SIZE]) if offset < count else [],
        "count": count,
        "has_next": offset + PAGE_SIZE < count,
    }


def lookup_numbers(numbers: list[str]) -> dict:
    order = dict.fromkeys(normalize_part(number) for number in numbers)
    order.pop("", None)
    positions = {key: i for i, key in enumerate(order)}
    parts = EcoPartSpec.objects.annotate(number=Upper(Trim("part_no"))).filter(number__in=positions)
    matches = sorted(parts, key=lambda part: (positions[part.number], part.pk))
    return {"results": part_options(matches), "count": len(matches), "has_next": False}
