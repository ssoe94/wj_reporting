from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from django.test import TestCase

from .eco_lookup import PAGE_SIZE, lookup_numbers, part_options, search_parts
from .models import EcoPartSpec, InventorySnapshot, PartSpec


class EcoLookupTests(TestCase):
    def test_search_priority_and_excel_exact_match(self):
        EcoPartSpec.objects.create(part_no="1", description="Base AAN")
        EcoPartSpec.objects.create(part_no="2", model_code="AAN-65")
        EcoPartSpec.objects.create(part_no="3AAN")
        EcoPartSpec.objects.create(part_no="AAN7")
        EcoPartSpec.objects.create(part_no=" AAN ")
        found = search_parts(" aan ", 1)
        self.assertEqual([part["part_no"] for part in found["results"]], ["AAN", "AAN7", "3AAN", "2", "1"])
        pasted = lookup_numbers(["aan7", "unknown", "3", " AAn ", "aan7", ""])
        self.assertEqual([part["part_no"] for part in pasted["results"]], ["AAN7", "AAN"])
        self.assertEqual(pasted["count"], 2)
        self.assertFalse(pasted["has_next"])

    def test_pages_are_stable_and_counted(self):
        EcoPartSpec.objects.bulk_create(
            EcoPartSpec(part_no=f"A{i:04}") for i in reversed(range(PAGE_SIZE + 1))
        )
        first = search_parts("", 1)
        self.assertEqual(first["count"], PAGE_SIZE + 1)
        self.assertTrue(first["has_next"])
        self.assertEqual(len(first["results"]), PAGE_SIZE)
        second = search_parts("a", 2)
        self.assertFalse(second["has_next"])
        self.assertEqual([part["part_no"] for part in second["results"]], [f"A{PAGE_SIZE:04}"])
        self.assertEqual(search_parts("a", 3)["results"], [])

    def test_stock_uses_effective_version_and_never_an_eco_primary_key(self):
        # Midnight in Shanghai is still the previous UTC date.
        now = datetime(2026, 12, 24, 16, 5, tzinfo=timezone.utc)
        today = date(2026, 12, 25)
        yesterday = today - timedelta(days=1)
        tomorrow = today + timedelta(days=1)
        matched = EcoPartSpec.objects.create(pk=8001, part_no="BASE", description="Base", model_code="65")
        missing = EcoPartSpec.objects.create(part_no="EMPTY")
        unlinked = EcoPartSpec.objects.create(part_no="OTHER")
        wrong = PartSpec.objects.create(pk=matched.pk, part_no="UNRELATED", valid_from=yesterday)
        old = PartSpec.objects.create(part_no="BASE", valid_from=yesterday)
        current = PartSpec.objects.create(part_no=" BASE ", valid_from=today)
        future = PartSpec.objects.create(part_no="BASE", valid_from=tomorrow)
        PartSpec.objects.create(part_no="EMPTY", valid_from=today)
        PartSpec.objects.create(part_no="OTHER", valid_from=tomorrow)
        with patch("django.utils.timezone.now", return_value=now):
            for spec in (wrong, old, future, current):
                InventorySnapshot.objects.create(part_spec=spec, qty=11)
            InventorySnapshot.objects.create(part_spec=current, qty=0)
            later = InventorySnapshot.objects.create(part_spec=current, qty=99)
            InventorySnapshot.objects.filter(pk=later.pk).update(collected_at=now + timedelta(hours=1))

            with self.assertNumQueries(2):
                a, b, c = part_options([matched, missing, unlinked])
        self.assertEqual(a, {
            "id": matched.pk, "part_no": "BASE", "description": "Base", "model_code": "65",
            "part_spec_id": current.pk, "valid_from": today, "stock_state": "ok",
            "stock_qty": 0, "stock_at": now,
        })
        self.assertEqual((b["stock_state"], b["stock_qty"], b["stock_at"]), ("missing", None, None))
        self.assertEqual((c["stock_state"], c["stock_qty"], c["part_spec_id"]), ("unlinked", None, None))

    def test_ambiguous_specs_do_not_show_either_stock(self):
        part = EcoPartSpec.objects.create(part_no="BASE")
        for number in ("BASE", " BASE"):
            spec = PartSpec.objects.create(part_no=number, valid_from=date(2020, 1, 1))
            InventorySnapshot.objects.create(part_spec=spec, qty=5)
        row, = part_options([part])
        self.assertEqual((row["stock_state"], row["part_spec_id"], row["stock_qty"]), ("unlinked", None, None))
