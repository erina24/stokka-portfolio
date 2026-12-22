"""PATCH differences and full-state validation, without ORM or database access."""

from copy import deepcopy
from datetime import datetime
import json
import unittest

from pydantic import ValidationError

from schemas.stock import StockPatchRequest, StockResponse
from tests.test_stock_response import stock_payload


class StockPatchRequestTests(unittest.TestCase):
    def validate(self, changes, current=None):
        context = {"current_stock": current} if current is not None else None
        return StockPatchRequest.model_validate({"expected_version": 1, **changes}, context=context)

    def assert_invalid(self, changes, current=None):
        with self.assertRaises(ValidationError):
            self.validate(changes, current)

    def test_minimal_api_example_and_omitted_fields(self):
        payload = {"expected_version": 1, "quantity": 2}
        request = StockPatchRequest.model_validate_json(json.dumps(payload))
        self.assertEqual(request.model_dump(exclude_unset=True), payload)
        self.assertEqual(request.model_fields_set, set(payload))

    def test_expected_version_is_required_and_strict_positive(self):
        with self.assertRaises(ValidationError):
            StockPatchRequest.model_validate({"quantity": 2})
        for value in (0, -1, True, 1.0, "1", None):
            with self.subTest(value=value):
                self.assert_invalid({"expected_version": value})

    def test_explicit_null_is_preserved_for_clearable_fields(self):
        for field in ("category_minor_code", "storage_location_code", "expiry_type", "category_major_custom"):
            with self.subTest(field=field):
                self.assertEqual(self.validate({field: None}).model_dump(exclude_unset=True),
                                 {"expected_version": 1, field: None})
        self.validate({"content_amount": None, "content_unit": None})

    def test_estimated_patch_preserves_the_supplied_date_in_full_state(self):
        current = StockResponse.model_validate(stock_payload())
        changes = {"expiry_type": "estimated", "expiry_precision": "day", "expires_on": "2027-07-15"}
        patch = self.validate(changes, current)
        self.assertEqual(patch.model_dump(mode="json", exclude_unset=True), {"expected_version": 1, **changes})
        self.assertEqual(current.expiry_type, "best_before")
        self.assert_invalid({"expiry_type": "estimated", "expires_on": "2027-07-15"}, current)
        self.assert_invalid({"expiry_type": "estimated", "expires_on": None}, current)

    def test_estimated_current_stock_allows_omission_clear_and_other_types(self):
        current = StockResponse.model_validate(stock_payload(expiry_type="estimated"))
        patch = self.validate({"quantity": 2}, current)
        self.assertNotIn("expiry_type", patch.model_dump(exclude_unset=True))
        self.assertEqual(current.expiry_type, "estimated")
        for value in (None, "best_before", "use_by"):
            with self.subTest(expiry_type=value):
                patch = self.validate({"expiry_type": value}, current)
                self.assertEqual(patch.model_dump(exclude_unset=True), {"expected_version": 1, "expiry_type": value})

    def test_non_nullable_fields_reject_explicit_null(self):
        for field in ("name", "quantity_type", "quantity", "unit_code", "remaining_level",
                      "category_major_code"):
            with self.subTest(field=field):
                self.assert_invalid({field: None})

    def test_json_schema_distinguishes_omission_and_null(self):
        schema = StockPatchRequest.model_json_schema()
        self.assertEqual(schema["required"], ["expected_version"])
        self.assertEqual(schema["properties"]["name"]["type"], "string")
        self.assertIn({"type": "null"}, schema["properties"]["category_minor_code"]["anyOf"])

    def test_non_nullable_optional_fields_have_no_schema_default(self):
        fields = ("name", "quantity_type", "quantity", "unit_code", "remaining_level",
                  "category_major_code")
        for mode in ("validation", "serialization"):
            schema = StockPatchRequest.model_json_schema(mode=mode)
            for field in fields:
                with self.subTest(mode=mode, field=field):
                    self.assertNotIn(field, schema["required"])
                    self.assertNotIn("default", schema["properties"][field])
                    self.assertNotEqual(schema["properties"][field].get("type"), "null")
                    self.assertNotIn({"type": "null"}, schema["properties"][field].get("anyOf", []))
        request = self.validate({})
        self.assertEqual(request.model_dump(exclude_unset=True), {"expected_version": 1})

    def test_nullable_fields_keep_their_null_schema_default(self):
        for mode in ("validation", "serialization"):
            schema = StockPatchRequest.model_json_schema(mode=mode)
            for field in ("content_amount", "content_unit", "expiry_type", "category_major_custom",
                          "category_minor_code", "storage_location_code"):
                with self.subTest(mode=mode, field=field):
                    definition = schema["properties"][field]
                    self.assertIn("default", definition)
                    self.assertIsNone(definition["default"])
                    self.assertIn({"type": "null"}, definition["anyOf"])

    def test_expiry_schema_allows_null_but_does_not_publish_an_omission_default(self):
        for mode in ("validation", "serialization"):
            schema = StockPatchRequest.model_json_schema(mode=mode)
            for field in ("expires_on", "expiry_precision"):
                with self.subTest(mode=mode, field=field):
                    self.assertNotIn(field, schema["required"])
                    self.assertNotIn("default", schema["properties"][field])
                    self.assertIn({"type": "null"}, schema["properties"][field]["anyOf"])

    def test_explicit_expiry_clear_requires_all_three_nulls(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        self.assertEqual(self.validate(nulls).model_dump(exclude_unset=True),
                         {"expected_version": 1, **nulls})
        for changes in ({"expires_on": None}, {"expiry_precision": None},
                        {"expires_on": None, "expiry_precision": None},
                        {**nulls, "expiry_type": "estimated"},
                        {**nulls, "expiry_precision": "month"}):
            with self.subTest(changes=changes):
                self.assert_invalid(changes)

    def test_context_distinguishes_keep_clear_and_replenish(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        for base, empty, replenish in (
            (stock_payload(), {"quantity": 0}, {"quantity": 1}),
            (stock_payload(quantity_type="bulk", quantity=None, unit_code=None, remaining_level="half"),
             {"remaining_level": "empty"}, {"remaining_level": "low"}),
        ):
            with self.subTest(quantity_type=base["quantity_type"]):
                current = StockResponse.model_validate(base)
                before = current.model_dump()
                kept = self.validate(empty, current).model_dump(exclude_unset=True)
                self.assertNotIn("expires_on", kept)
                self.assertEqual(current.model_dump(), before)
                self.validate({**empty, **nulls}, current)
                self.assert_invalid(nulls, current)
                undated = StockResponse.model_validate({**base, **empty, **nulls})
                self.validate({"name": "期限なし"}, undated)
                self.assert_invalid(replenish, undated)
                self.assert_invalid({**replenish, "expires_on": "2027-07-15"}, undated)
                self.assert_invalid({**replenish, "expiry_precision": "day"}, undated)
                self.validate({**replenish, "expires_on": "2027-07-15", "expiry_precision": "day"}, undated)
                self.assert_invalid({**replenish, "expires_on": "2027-07-15", "expiry_precision": "month"}, undated)

    def test_null_expiry_mode_switches_are_validated_after_merging(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        count = StockResponse.model_validate(stock_payload(quantity=0, **nulls))
        bulk = StockResponse.model_validate(stock_payload(
            quantity_type="bulk", quantity=None, unit_code=None, remaining_level="empty", **nulls,
        ))
        self.validate({"quantity_type": "bulk", "remaining_level": "empty"}, count)
        self.validate({"quantity_type": "count", "quantity": 0, "unit_code": "bag"}, bulk)
        self.assert_invalid({"quantity_type": "bulk", "remaining_level": "low"}, count)
        self.assert_invalid({"quantity_type": "count", "quantity": 1, "unit_code": "bag"}, bulk)

    def test_quantity_boundaries_and_empty_bulk_update(self):
        for quantity in (0, 999):
            self.assertEqual(self.validate({"quantity": quantity}).quantity, quantity)
        self.assertEqual(self.validate({"remaining_level": "empty"}).remaining_level, "empty")
        for quantity in (-1, 1000, 1.0, True, "1"):
            with self.subTest(quantity=quantity):
                self.assert_invalid({"quantity": quantity})

    def test_name_and_custom_category_boundaries(self):
        for name in ("米", "あ" * 50):
            self.validate({"name": name})
        for name in ("あ", "あ" * 20):
            self.validate({"category_major_custom": name})
        for changes in ({"name": ""}, {"name": "あ" * 51}, {"name": "\t\u3000"},
                        {"category_major_custom": " "}, {"category_major_custom": "あ" * 21}):
            with self.subTest(changes=changes):
                self.assert_invalid(changes)

    def test_enums_and_code_types(self):
        for changes in ({"quantity_type": "unknown"}, {"remaining_level": "unknown"},
                        {"expiry_type": "unknown"}, {"expiry_precision": "year"},
                        {"content_unit": "mL"}):
            self.assert_invalid(changes)
        for field in ("unit_code", "category_major_code", "category_minor_code", "storage_location_code"):
            self.validate({field: "future_code"})
            for value in ("", 123, True, []):
                with self.subTest(field=field, value=value):
                    self.assert_invalid({field: value})

    def test_content_amount_limits_and_pair(self):
        for amount in (0.01, 70.12, 999999.99):
            self.validate({"content_amount": amount, "content_unit": "ml"})
        for amount in (0, -1, 1000000, 70.125, True, "70", float("inf"), float("nan")):
            self.assert_invalid({"content_amount": amount, "content_unit": "g"})
        for changes in ({"content_amount": 70, "content_unit": None},
                        {"content_amount": None, "content_unit": "g"}):
            self.assert_invalid(changes)

    def test_date_format_and_month_end_when_both_are_supplied(self):
        for value in ("2024-02-29", "2027-02-28", "2020-01-31"):
            self.validate({"expires_on": value, "expiry_precision": "month"})
        for value in ("2027-02-27", "2027-02-29", 0, "2027-07-31T00:00:00", datetime(2027, 7, 31)):
            self.assert_invalid({"expires_on": value, "expiry_precision": "month"})
        self.validate({"expires_on": "2027-07-15"})

    def test_known_count_bulk_conflicts_are_rejected(self):
        self.assert_invalid({"quantity_type": "count", "remaining_level": "half"})
        self.assert_invalid({"quantity_type": "bulk", "quantity": 1})
        self.assert_invalid({"quantity_type": "bulk", "unit_code": "can"})

    def test_unknown_and_server_owned_fields_are_rejected(self):
        for field in ("id", "household_id", "version", "input_method", "template_id", "unexpected"):
            self.assert_invalid({field: "1"})

    def test_context_validates_month_precision_against_existing_date(self):
        month = StockResponse.model_validate(stock_payload())
        self.assert_invalid({"expires_on": "2027-07-15"}, month)
        self.validate({"expires_on": "2027-07-15", "expiry_precision": "day"}, month)
        day = StockResponse.model_validate(stock_payload(expires_on="2027-07-15", expiry_precision="day"))
        self.assert_invalid({"expiry_precision": "month"}, day)

    def test_context_validates_content_against_existing_pair(self):
        empty = StockResponse.model_validate(stock_payload())
        full = StockResponse.model_validate(stock_payload(content_amount=70, content_unit="g"))
        self.validate({"content_amount": 80}, full)
        self.assert_invalid({"content_amount": 80}, empty)
        self.assert_invalid({"content_unit": None}, full)
        self.validate({"content_amount": None, "content_unit": None}, full)

    def test_context_validates_other_category_after_merging(self):
        normal = StockResponse.model_validate(stock_payload(category_minor_code=None))
        other = StockResponse.model_validate(stock_payload(category_major_code="other", category_minor_code=None,
                                                           category_major_custom="非常食"))
        self.assert_invalid({"category_major_code": "other"}, normal)
        self.assert_invalid({"category_major_custom": "非常食"}, normal)
        self.assert_invalid({"category_major_custom": None}, other)
        self.assert_invalid({"category_major_code": "fish"}, other)
        self.validate({"category_major_code": "fish", "category_major_custom": None}, other)
        self.validate({"category_major_code": "other", "category_major_custom": "非常食"}, normal)

    def test_context_allows_mode_changes_only_with_new_required_fields(self):
        count = StockResponse.model_validate(stock_payload())
        bulk = StockResponse.model_validate(stock_payload(
            quantity_type="bulk", quantity=None, unit_code=None, remaining_level="half",
        ))
        self.validate({"quantity_type": "bulk", "remaining_level": "half"}, count)
        self.validate({"quantity_type": "count", "quantity": 0, "unit_code": "bag"}, bulk)
        self.assert_invalid({"quantity_type": "bulk"}, count)
        self.assert_invalid({"quantity_type": "count", "quantity": 1}, bulk)
        self.assert_invalid({"quantity_type": "count", "unit_code": "can"}, bulk)
        self.assert_invalid({"remaining_level": "half"}, count)
        self.assert_invalid({"quantity": 1}, bulk)
        self.validate({"remaining_level": "empty"}, bulk)

    def test_context_validation_does_not_mutate_stock_or_check_db_version(self):
        current = StockResponse.model_validate(stock_payload(version=3))
        before = current.model_dump()
        payload = {"name": " ツナ缶 ", "quantity": 0}
        original = deepcopy(payload)
        patch = self.validate(payload, current)
        self.assertEqual(current.model_dump(), before)
        self.assertEqual(payload, original)
        self.assertEqual(patch.name, " ツナ缶 ")
        self.assertEqual(patch.expected_version, 1)


if __name__ == "__main__":
    unittest.main()
