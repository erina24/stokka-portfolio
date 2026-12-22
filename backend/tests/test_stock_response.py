"""Stock response contracts from Draft API design v0.3.2 (no database)."""

from copy import deepcopy
from decimal import Decimal
import json
import unittest

from pydantic import ValidationError

from schemas.stock import StockCreateRequest, StockListResponse, StockPatchRequest, StockResponse
from tests.test_stock_create import bulk_payload, count_payload


def stock_payload(**changes):
    return {
        **count_payload(),
        "id": "101",
        "version": 1,
        "input_method": "manual",
        "template_id": None,
        "remaining_level": None,
        "content_amount": None,
        "content_unit": None,
        "storage_location_code": None,
        "tags": [],
        **changes,
    }


class StockResponseTests(unittest.TestCase):
    def assert_invalid(self, **changes):
        with self.assertRaises(ValidationError):
            StockResponse.model_validate(stock_payload(**changes))

    def test_registration_source_survives_readback_and_deleted_template(self):
        for method, template_id in (("manual", None), ("photo", None), ("template", "501"), ("template", None)):
            payload = stock_payload(input_method=method, template_id=template_id)
            with self.subTest(method=method, template_id=template_id):
                response = StockResponse.model_validate_json(json.dumps(payload))
                self.assertEqual(response.model_dump(mode="json"), payload)
                self.assertEqual(StockListResponse(items=[response]).model_dump(mode="json"), {"items": [payload]})

    def test_registration_fields_are_required_in_response_schema(self):
        schema = StockResponse.model_json_schema()
        for field in ("input_method", "template_id"):
            self.assertIn(field, schema["required"])
            self.assertNotIn("default", schema["properties"][field])
        self.assertIn({"type": "null"}, schema["properties"]["template_id"]["anyOf"])
        self.assertNotIn("anyOf", schema["properties"]["input_method"])

    def test_registration_response_rejects_invalid_types_and_id_ranges(self):
        for changes in ({"input_method": None}, {"input_method": "voice"}, {"template_id": 501},
                        {"template_id": "0"}, {"template_id": "9223372036854775808"}):
            with self.subTest(changes=changes):
                self.assert_invalid(**changes)

    def test_null_expiry_round_trips_in_detail_and_list_with_required_keys(self):
        for changes in ({"quantity": 0}, {"quantity_type": "bulk", "quantity": None,
                                         "unit_code": None, "remaining_level": "empty"}):
            payload = stock_payload(**changes, expires_on=None, expiry_precision=None, expiry_type=None)
            with self.subTest(quantity_type=payload["quantity_type"]):
                response = StockResponse.model_validate_json(json.dumps(payload))
                self.assertEqual(response.model_dump(mode="json"), payload)
                listing = StockListResponse(items=[response])
                self.assertEqual(listing.model_dump(mode="json"), {"items": [payload]})
                for field in ("expires_on", "expiry_precision", "expiry_type"):
                    missing = dict(payload)
                    del missing[field]
                    with self.assertRaises(ValidationError):
                        StockResponse.model_validate(missing)

    def test_null_expiry_response_rejects_inconsistent_states(self):
        for changes in (
            {"quantity": 0, "expires_on": None},
            {"quantity": 0, "expiry_precision": None},
            {"quantity": 0, "expires_on": None, "expiry_precision": None},
            {"expires_on": None, "expiry_precision": None, "expiry_type": None},
            {"quantity_type": "bulk", "quantity": None, "unit_code": None, "remaining_level": "low",
             "expires_on": None, "expiry_precision": None, "expiry_type": None},
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(**changes)

    def test_count_response_round_trips_all_keys(self):
        payload = stock_payload(content_amount=70, content_unit="g")
        response = StockResponse.model_validate_json(json.dumps(payload))
        self.assertEqual(response.model_dump(mode="json"), payload)

    def test_estimated_response_and_list_preserve_user_dates(self):
        payloads = [
            stock_payload(expiry_type="estimated", expiry_precision="day", expires_on="2027-07-15"),
            stock_payload(**bulk_payload(expiry_type="estimated"), quantity=None, unit_code=None, id="102"),
        ]
        for payload in payloads:
            with self.subTest(quantity_type=payload["quantity_type"]):
                response = StockResponse.model_validate_json(json.dumps(payload))
                self.assertEqual(response.model_dump(mode="json"), payload)
        listing = StockListResponse.model_validate_json(json.dumps({"items": payloads}))
        self.assertEqual(listing.model_dump(mode="json"), {"items": payloads})

    def test_expiry_type_json_schema_includes_estimated_and_null(self):
        for model in (StockCreateRequest, StockPatchRequest, StockResponse):
            with self.subTest(model=model.__name__):
                field = model.model_json_schema()["properties"]["expiry_type"]
                string_schema = next(part for part in field["anyOf"] if part.get("type") == "string")
                self.assertEqual(string_schema["enum"], ["best_before", "use_by", "estimated"])
                self.assertIn({"type": "null"}, field["anyOf"])

    def test_bulk_response_includes_null_count_fields_and_empty(self):
        for level in ("full", "half", "low", "empty"):
            with self.subTest(level=level):
                payload = stock_payload(
                    quantity_type="bulk", quantity=None, unit_code=None,
                    remaining_level=level,
                )
                response = StockResponse.model_validate(payload)
                self.assertEqual(response.model_dump(mode="json"), payload)

    def test_ids_are_digit_strings_without_losing_large_integer_precision(self):
        for value in ("101", "9007199254740993", "9223372036854775807"):
            with self.subTest(valid=value):
                self.assertEqual(StockResponse.model_validate(stock_payload(id=value)).id, value)
        for value in (101, True, None, "", "abc", "1.0", "-1", "１２３"):
            with self.subTest(invalid=value):
                self.assert_invalid(id=value)

    def test_version_is_a_positive_strict_integer(self):
        for value in (1, 2):
            self.assertEqual(StockResponse.model_validate(stock_payload(version=value)).version, value)
        for value in (0, -1, True, 1.0, "1", None):
            with self.subTest(value=value):
                self.assert_invalid(version=value)

    def test_all_response_fields_are_required_even_when_nullable(self):
        payload = stock_payload()
        for field in payload:
            with self.subTest(field=field):
                missing = deepcopy(payload)
                del missing[field]
                with self.assertRaises(ValidationError):
                    StockResponse.model_validate(missing)

    def test_count_bulk_inconsistencies_are_rejected(self):
        for changes in (
            {"quantity": None}, {"unit_code": None}, {"remaining_level": "half"},
            {"quantity_type": "bulk", "remaining_level": "empty"},
            {"quantity_type": "bulk", "quantity": None, "unit_code": None},
            {"remaining_level": "unknown"},
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(**changes)

    def test_quantity_and_text_boundaries(self):
        for changes in ({"quantity": 0}, {"quantity": 999}, {"name": "米"}, {"name": "あ" * 50}):
            StockResponse.model_validate(stock_payload(**changes))
        for changes in (
            {"quantity": -1}, {"quantity": 1000}, {"quantity": True}, {"quantity": "1"},
            {"name": ""}, {"name": "あ" * 51}, {"name": " \t\u3000"},
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(**changes)

    def test_expired_dates_and_month_end_are_preserved(self):
        for value in ("2024-02-29", "2027-02-28", "2020-01-31"):
            self.assertEqual(
                StockResponse.model_validate(stock_payload(expires_on=value)).model_dump(mode="json")["expires_on"],
                value,
            )
        for value in ("2027-02-27", "2027-02-29", 123, None, "2027-07-31T00:00:00"):
            with self.subTest(value=value):
                self.assert_invalid(expires_on=value)

    def test_nullable_fields_and_other_category(self):
        response = StockResponse.model_validate(stock_payload(
            expiry_type=None, category_minor_code=None,
            category_major_code="other", category_major_custom="非常食",
        ))
        self.assertEqual(response.category_major_custom, "非常食")
        for changes in (
            {"category_major_code": "other", "category_minor_code": None}, {"category_major_custom": "非常食"},
            {"category_major_code": "other", "category_major_custom": " "},
            {"category_major_code": "other", "category_major_custom": "あ" * 21},
            {"storage_location_code": ""}, {"expiry_type": "unknown"},
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(**changes)

    def test_content_amount_pair_limits_and_json_number(self):
        for amount in (0.01, 999999.99, Decimal("70.12")):
            response = StockResponse.model_validate(stock_payload(content_amount=amount, content_unit="g"))
            self.assertIsInstance(json.loads(response.model_dump_json())["content_amount"], (int, float))
        for changes in (
            {"content_amount": 70}, {"content_unit": "g"},
            {"content_amount": 70, "content_unit": "kg"},
            *({"content_amount": x, "content_unit": "g"} for x in
              (0, -1, 1000000, 70.125, True, "70", float("inf"), float("nan"))),
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(**changes)

    def test_unknown_fields_are_rejected(self):
        for field in ("household_id", "unexpected"):
            with self.subTest(field=field):
                self.assert_invalid(**{field: "1"})


class StockListResponseTests(unittest.TestCase):
    def test_empty_list_is_explicit(self):
        self.assertEqual(StockListResponse(items=[]).model_dump(mode="json"), {"items": []})

    def test_duplicate_products_and_zero_or_expired_stock_are_preserved(self):
        items = [stock_payload(quantity=0, expires_on="2020-01-31"), stock_payload(id="102")]
        response = StockListResponse.model_validate({"items": items})
        self.assertEqual(response.model_dump(mode="json"), {"items": items})

    def test_missing_null_or_invalid_items_are_rejected(self):
        for payload in ({}, {"items": None}, {"items": {}}, {"items": [None]}, {"items": [{}]},
                        {"items": [], "total": 0}):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    StockListResponse.model_validate(payload)


if __name__ == "__main__":
    unittest.main()
