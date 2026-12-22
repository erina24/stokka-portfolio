"""Database-free tests for the POST /v1/stocks request contract.

Run from the repository root:
    python -m unittest discover -s backend/tests -t backend -v
"""

from copy import deepcopy
from datetime import date, datetime
import json
import unittest

from pydantic import ValidationError

from schemas.stock import StockCreateRequest


def count_payload(**changes):
    return {
        "name": "ツナ缶",
        "quantity_type": "count",
        "quantity": 3,
        "unit_code": "can",
        "expires_on": "2027-07-31",
        "expiry_precision": "month",
        "expiry_type": "best_before",
        "category_major_code": "fish",
        "category_major_custom": None,
        "category_minor_code": "canned_fish_in_oil",
        **changes,
    }


def bulk_payload(**changes):
    payload = count_payload(
        name="パスタ",
        quantity_type="bulk",
        remaining_level="full",
        expiry_type=None,
        category_major_code="staple",
        category_minor_code="dried_noodles",
    )
    del payload["quantity"]
    del payload["unit_code"]
    return {**payload, **changes}


class StockCreateRequestTests(unittest.TestCase):
    def assert_invalid(self, payload):
        with self.assertRaises(ValidationError):
            StockCreateRequest.model_validate(payload)

    def test_registration_method_defaults_and_manual_photo_null_ids(self):
        for changes in ({}, {"template_id": None}, {"input_method": "manual"},
                        {"input_method": "photo"}, {"input_method": "photo", "template_id": None}):
            with self.subTest(changes=changes):
                request = StockCreateRequest.model_validate_json(json.dumps(count_payload(**changes)))
                self.assertEqual(request.input_method, changes.get("input_method", "manual"))
                self.assertIsNone(request.template_id)

    def test_registration_method_rejects_null_blank_and_wrong_types_at_its_field(self):
        for value in (None, "", " ", "voice", "Manual", 1, True, [], {}):
            with self.subTest(value=value), self.assertRaises(ValidationError) as caught:
                StockCreateRequest.model_validate(count_payload(input_method=value))
            self.assertIn(("input_method",), [e["loc"] for e in caught.exception.errors()])

    def test_template_source_requires_id_at_template_id_field(self):
        for changes in ({"input_method": "template"}, {"input_method": "template", "template_id": None}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError) as caught:
                StockCreateRequest.model_validate(count_payload(**changes))
            self.assertIn(("template_id",), [e["loc"] for e in caught.exception.errors()])

    def test_template_id_format_and_bigint_boundaries(self):
        for value in ("1", "9007199254740993", "9223372036854775807", "0001", "0" * 5000 + "1"):
            with self.subTest(value=value[:30]):
                request = StockCreateRequest.model_validate(count_payload(input_method="template", template_id=value))
                self.assertEqual(request.template_id, value)
        for value in (0, 1, 1.0, True, [], {}, "", "0", "00", "-1", "+1", "1.0", "1e2", "１", "1\n",
                      " 1", "1 ", "9223372036854775808", "9" * 5000):
            with self.subTest(value=str(value)[:30]), self.assertRaises(ValidationError) as caught:
                StockCreateRequest.model_validate(count_payload(input_method="template", template_id=value))
            self.assertIn(("template_id",), [e["loc"] for e in caught.exception.errors()])

    def test_manual_and_photo_cannot_carry_template_id(self):
        for changes in ({"template_id": "1"}, {"input_method": "manual", "template_id": "1"},
                        {"input_method": "photo", "template_id": "1"}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError) as caught:
                StockCreateRequest.model_validate(count_payload(**changes))
            self.assertIn(("template_id",), [e["loc"] for e in caught.exception.errors()])

    def test_count_and_bulk_api_examples_accept_json(self):
        for payload in (count_payload(), bulk_payload()):
            with self.subTest(quantity_type=payload["quantity_type"]):
                request = StockCreateRequest.model_validate_json(
                    json.dumps(payload, ensure_ascii=False)
                )
                self.assertEqual(request.name, payload["name"])
                self.assertEqual(request.expires_on, date(2027, 7, 31))

    def test_name_length_boundaries(self):
        for name in ("米", "あ" * 50):
            with self.subTest(valid_length=len(name)):
                self.assertEqual(
                    StockCreateRequest.model_validate(count_payload(name=name)).name, name
                )
        for name in ("", "あ" * 51, None, 123):
            with self.subTest(invalid_name=name):
                self.assert_invalid(count_payload(name=name))

    def test_count_quantity_boundaries(self):
        for quantity in (0, 999):
            with self.subTest(valid_quantity=quantity):
                self.assertEqual(
                    StockCreateRequest.model_validate(
                        count_payload(quantity=quantity)
                    ).quantity,
                    quantity,
                )
        for quantity in (-1, 1000, 1.5, 1.0, True, False, "3", None):
            with self.subTest(invalid_quantity=quantity):
                self.assert_invalid(count_payload(quantity=quantity))

    def test_name_and_custom_category_reject_whitespace_only(self):
        for make_payload in (count_payload, bulk_payload):
            for field in ("name", "category_major_custom"):
                for value in (" ", "   ", "\t\n", "\u3000", " \t\u3000\n"):
                    changes = {field: value}
                    if field == "category_major_custom":
                        changes["category_major_code"] = "other"
                    payload = make_payload(**changes)
                    with self.subTest(
                        quantity_type=payload["quantity_type"], field=field, value=value
                    ):
                        with self.assertRaises(ValidationError) as caught:
                            StockCreateRequest.model_validate_json(json.dumps(payload))
                        self.assertIn(
                            (field,), [error["loc"] for error in caught.exception.errors()]
                        )

    def test_count_requires_quantity_and_unit_code(self):
        for field in ("quantity", "unit_code"):
            for missing in (True, False):
                with self.subTest(field=field, missing=missing):
                    payload = count_payload()
                    if missing:
                        del payload[field]
                    else:
                        payload[field] = None
                    self.assert_invalid(payload)
        self.assert_invalid(count_payload(unit_code=""))

    def test_count_rejects_remaining_level_even_null(self):
        for value in (None, "full", "half", "low", "empty"):
            with self.subTest(value=value):
                self.assert_invalid(count_payload(remaining_level=value))

    def test_bulk_allows_all_stock_levels(self):
        for level in ("full", "half", "low", "empty"):
            with self.subTest(valid_level=level):
                self.assertEqual(
                    StockCreateRequest.model_validate(
                        bulk_payload(remaining_level=level)
                    ).remaining_level,
                    level,
                )
        for level in (None, "unknown", ""):
            with self.subTest(invalid_level=level):
                self.assert_invalid(bulk_payload(remaining_level=level))
        payload = bulk_payload()
        del payload["remaining_level"]
        self.assert_invalid(payload)

    def test_zero_count_and_empty_bulk_allow_explicit_null_expiry(self):
        for payload in (
            count_payload(quantity=0, expires_on=None, expiry_precision=None, expiry_type=None),
            bulk_payload(remaining_level="empty", expires_on=None, expiry_precision=None, expiry_type=None),
        ):
            with self.subTest(quantity_type=payload["quantity_type"]):
                request = StockCreateRequest.model_validate_json(json.dumps(payload))
                for field in ("expires_on", "expiry_precision", "expiry_type"):
                    self.assertIsNone(getattr(request, field))
                    self.assertIn(field, request.model_fields_set)

    def test_null_expiry_requires_zero_stock_and_all_three_explicit_nulls(self):
        # Explicit three-null input is a provisional client contract.
        for base in (count_payload(quantity=0), bulk_payload(remaining_level="empty")):
            for changes in (
                {"expires_on": None}, {"expiry_precision": None},
                {"expires_on": None, "expiry_precision": None, "expiry_type": "estimated"},
            ):
                with self.subTest(base=base["quantity_type"], changes=changes):
                    self.assert_invalid({**base, **changes})
            nulls = {**base, "expires_on": None, "expiry_precision": None, "expiry_type": None}
            for field in ("expires_on", "expiry_precision", "expiry_type"):
                missing = {**nulls}
                del missing[field]
                with self.subTest(missing=field, base=base["quantity_type"]):
                    self.assert_invalid(missing)
        for base in (count_payload(quantity=1), count_payload(quantity=999),
                     *(bulk_payload(remaining_level=level) for level in ("full", "half", "low"))):
            self.assert_invalid({**base, "expires_on": None, "expiry_precision": None, "expiry_type": None})

    def test_zero_stock_preserves_optional_dates_and_types(self):
        for base in (count_payload(quantity=0), bulk_payload(remaining_level="empty")):
            for expiry_type in (None, "best_before", "use_by", "estimated"):
                request = StockCreateRequest.model_validate({**base, "expiry_type": expiry_type})
                self.assertEqual(request.expires_on, date(2027, 7, 31))
                self.assertEqual(request.expiry_precision, "month")
                self.assertEqual(request.expiry_type, expiry_type)

    def test_bulk_rejects_count_fields_even_null(self):
        for changes in (
            {"quantity": 0},
            {"quantity": None},
            {"unit_code": "bag"},
            {"unit_code": None},
            {"quantity": 1, "unit_code": "bag"},
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(bulk_payload(**changes))

    def test_month_end_including_leap_years(self):
        for value in ("2027-01-31", "2027-04-30", "2023-02-28", "2024-02-29", "2000-02-29", "2100-02-28"):
            with self.subTest(valid_date=value):
                request = StockCreateRequest.model_validate(count_payload(expires_on=value))
                self.assertEqual(request.expires_on.isoformat(), value)
        for value in ("2027-01-30", "2027-04-29", "2024-02-28", "2023-02-29", "2100-02-29"):
            with self.subTest(invalid_date=value):
                self.assert_invalid(count_payload(expires_on=value))

    def test_day_precision_and_past_dates_are_allowed(self):
        request = StockCreateRequest.model_validate(
            count_payload(expires_on="2000-01-02", expiry_precision="day")
        )
        self.assertEqual(request.expires_on, date(2000, 1, 2))
        payload = count_payload(expires_on="2027-07-15")
        del payload["expiry_precision"]
        self.assertEqual(StockCreateRequest.model_validate(payload).expiry_precision, "day")

    def test_date_format_does_not_accept_timestamps_or_datetimes(self):
        for value in ("20270731", "2027-7-31", "2027-07", "2027-07-31T00:00:00", 1816992000, True, None, datetime(2027, 7, 31)):
            with self.subTest(value=value):
                self.assert_invalid(count_payload(expires_on=value))
        self.assertEqual(
            StockCreateRequest.model_validate(
                count_payload(expires_on=date(2027, 7, 31))
            ).expires_on,
            date(2027, 7, 31),
        )

    def test_content_amount_and_unit_pair(self):
        for amount, unit in ((70, "g"), (150.5, "ml"), (None, None)):
            with self.subTest(amount=amount, unit=unit):
                request = StockCreateRequest.model_validate(
                    count_payload(content_amount=amount, content_unit=unit)
                )
                self.assertEqual(request.content_amount, amount)
                self.assertEqual(request.content_unit, unit)
        request = StockCreateRequest.model_validate(count_payload())
        self.assertIsNone(request.content_amount)
        self.assertIsNone(request.content_unit)
        for changes in (
            {"content_amount": 70},
            {"content_unit": "g"},
            {"content_amount": 70, "content_unit": "kg"},
            {"content_amount": 70, "content_unit": "mL"},
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(count_payload(**changes))

    def test_content_pair_rejects_one_null_value(self):
        for make_payload in (count_payload, bulk_payload):
            for changes in (
                {"content_amount": 70, "content_unit": None},
                {"content_amount": None, "content_unit": "g"},
            ):
                payload = make_payload(**changes)
                with self.subTest(
                    quantity_type=payload["quantity_type"], changes=changes
                ):
                    self.assert_invalid(payload)

    def test_content_amount_is_a_finite_json_number(self):
        for value in (True, "70", float("inf"), float("-inf"), float("nan")):
            with self.subTest(value=value):
                self.assert_invalid(count_payload(content_amount=value, content_unit="g"))

    def test_content_amount_boundaries_are_preserved_without_rounding(self):
        for make_payload in (count_payload, bulk_payload):
            for amount in (0.01, 70, 70.1, 70.12, 999999.99):
                payload = make_payload(content_amount=amount, content_unit="g")
                with self.subTest(
                    quantity_type=payload["quantity_type"], amount=amount
                ):
                    request = StockCreateRequest.model_validate_json(json.dumps(payload))
                    self.assertEqual(request.content_amount, amount)

    def test_content_amount_rejects_range_and_precision_violations(self):
        for make_payload in (count_payload, bulk_payload):
            for amount in (0, -1, 1000000, 70.125, 0.001, 70.1201):
                payload = make_payload(content_amount=amount, content_unit="g")
                with self.subTest(
                    quantity_type=payload["quantity_type"], amount=amount
                ):
                    self.assert_invalid(payload)
                    with self.assertRaises(ValidationError) as caught:
                        StockCreateRequest.model_validate_json(json.dumps(payload))
                    self.assertIn(
                        ("content_amount",),
                        [error["loc"] for error in caught.exception.errors()],
                    )

    def test_minor_category_null_or_omitted_is_allowed(self):
        payload = count_payload(category_minor_code=None)
        self.assertIsNone(StockCreateRequest.model_validate(payload).category_minor_code)
        del payload["category_minor_code"]
        self.assertIsNone(StockCreateRequest.model_validate(payload).category_minor_code)

    def test_other_without_minor_requires_custom_name_within_twenty_characters(self):
        for name in ("あ", "非常食", "あ" * 20):
            with self.subTest(valid_name=name):
                request = StockCreateRequest.model_validate(
                    count_payload(category_major_code="other", category_minor_code=None, category_major_custom=name)
                )
                self.assertEqual(request.category_major_custom, name)
        for name in (None, "", "あ" * 21):
            with self.subTest(invalid_name=name):
                self.assert_invalid(count_payload(category_major_code="other", category_minor_code=None,
                                                  category_major_custom=name))
        self.assert_invalid(count_payload(category_major_custom="非常食"))

    def test_storage_location_can_be_omitted_or_null(self):
        for make_payload in (count_payload, bulk_payload):
            for changes in ({}, {"storage_location_code": None}):
                payload = make_payload(**changes)
                with self.subTest(
                    quantity_type=payload["quantity_type"], changes=changes
                ):
                    request = StockCreateRequest.model_validate(payload)
                    self.assertIsNone(request.storage_location_code)
                    self.assertEqual(
                        "storage_location_code" in request.model_fields_set,
                        "storage_location_code" in changes,
                    )

    def test_storage_location_rejects_empty_string_and_invalid_types(self):
        for make_payload in (count_payload, bulk_payload):
            for value in ("", 123, 1.5, True, [], {}):
                payload = make_payload(storage_location_code=value)
                with self.subTest(
                    quantity_type=payload["quantity_type"], value=value
                ):
                    self.assert_invalid(payload)

    def test_use_by_expiry_type_is_preserved(self):
        for make_payload in (count_payload, bulk_payload):
            payload = make_payload(expiry_type="use_by")
            with self.subTest(quantity_type=payload["quantity_type"]):
                request = StockCreateRequest.model_validate(payload)
                self.assertEqual(request.expiry_type, "use_by")

    def test_estimated_preserves_user_date_for_count_and_bulk(self):
        for make_payload in (count_payload, bulk_payload):
            for precision, expires_on in (("day", "2027-07-15"), ("month", "2024-02-29")):
                with self.subTest(quantity_type=make_payload()["quantity_type"], precision=precision):
                    payload = make_payload(expiry_type="estimated", expiry_precision=precision, expires_on=expires_on)
                    request = StockCreateRequest.model_validate_json(json.dumps(payload))
                    self.assertEqual(request.expiry_type, "estimated")
                    self.assertEqual(request.expires_on.isoformat(), expires_on)

    def test_estimated_still_requires_date_and_month_end(self):
        for changes in ({"expires_on": None}, {"expires_on": "2027-02"},
                        {"expires_on": "2027-02-29"}, {"expires_on": "2027-07-30"}):
            with self.subTest(changes=changes):
                self.assert_invalid(count_payload(expiry_type="estimated", **changes))
        payload = count_payload(expiry_type="estimated")
        del payload["expires_on"]
        self.assert_invalid(payload)

    def test_explicit_nullable_fields_are_required_on_creation(self):
        for field in ("expiry_type", "category_major_custom"):
            with self.subTest(field=field):
                payload = count_payload()
                del payload[field]
                self.assert_invalid(payload)
        self.assertIsNone(
            StockCreateRequest.model_validate(count_payload(expiry_type=None)).expiry_type
        )

    def test_required_fields_and_enum_values(self):
        for field in ("name", "quantity_type", "expires_on", "category_major_code"):
            with self.subTest(missing_field=field):
                payload = count_payload()
                del payload[field]
                self.assert_invalid(payload)
        for changes in (
            {"quantity_type": "unknown"},
            {"expiry_precision": "year"},
            {"expiry_type": "unknown"},
            {"category_major_code": ""},
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(count_payload(**changes))

    def test_master_codes_are_not_hardcoded_into_the_schema(self):
        request = StockCreateRequest.model_validate(count_payload(
            category_major_code="future_category",
            category_minor_code="future_minor",
            unit_code="future_unit",
            storage_location_code="future_location",
        ))
        self.assertEqual(request.category_major_code, "future_category")
        self.assertEqual(request.category_minor_code, "future_minor")

    def test_server_fields_and_unknown_fields_are_not_accepted(self):
        for field in ("household_id", "id", "version", "unexpected"):
            with self.subTest(field=field):
                self.assert_invalid(count_payload(**{field: "123"}))

    def test_input_is_not_mutated_or_trimmed(self):
        payload = count_payload(
            name=" ツナ缶 ",
            category_major_code="other",
            category_major_custom=" 非常食 ",
            content_amount=70,
            content_unit="g",
        )
        original = deepcopy(payload)
        request = StockCreateRequest.model_validate(payload)
        self.assertEqual(payload, original)
        self.assertEqual(request.name, " ツナ缶 ")
        self.assertEqual(request.category_major_custom, " 非常食 ")


if __name__ == "__main__":
    unittest.main()
