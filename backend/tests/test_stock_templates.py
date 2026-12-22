"""Shared template response contract and DB failure handling."""

from decimal import Decimal
import json
import unittest
from unittest import mock

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from schemas.stock_templates import StockTemplateResponse, StockTemplateListResponse
from services.stock_templates_service import StockTemplatesService


def template_payload(**changes):
    return {
        "template_id": "501", "name": "食品A", "category_major_code": "staple",
        "category_minor_code": "dried_noodles", "unit_code": "bag",
        "stockpile_group_code": None, "stockpile_group_name": None,
        "quantity_type": "count", "is_recommended": False,
        "content_amount": None, "content_unit": None, **changes,
    }


class StockTemplateResponseTests(unittest.TestCase):
    def test_stockpile_group_fields_are_required_nullable_and_not_fixed(self):
        for code, name in ((None, None), ("future_group", "新しい備蓄グループ")):
            payload = template_payload(stockpile_group_code=code, stockpile_group_name=name)
            self.assertEqual(StockTemplateResponse.model_validate(payload).model_dump(mode="json"), payload)
        for field in ("stockpile_group_code", "stockpile_group_name"):
            missing = template_payload()
            del missing[field]
            with self.subTest(field=field), self.assertRaises(ValidationError):
                StockTemplateResponse.model_validate(missing)
            for value in (1, True, [], {}):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    StockTemplateResponse.model_validate(template_payload(**{field: value}))

    def test_quantity_type_and_recommended_flag_are_required_and_strict(self):
        for quantity_type, recommended in (("count", False), ("bulk", True)):
            payload = template_payload(quantity_type=quantity_type, is_recommended=recommended)
            with self.subTest(quantity_type=quantity_type):
                self.assertEqual(StockTemplateResponse.model_validate(payload).model_dump(mode="json"), payload)
        for field, values in (
            ("quantity_type", (None, "", "bag", 1, True)),
            ("is_recommended", (None, "true", "false", 0, 1)),
        ):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    StockTemplateResponse.model_validate(template_payload(**{field: value}))

    def test_api_example_and_empty_list(self):
        for items in ([], [template_payload()]):
            payload = {"items": items}
            with self.subTest(items=items):
                self.assertEqual(StockTemplateListResponse.model_validate(payload).model_dump(mode="json"), payload)

    def test_db_decimal_is_a_json_number_and_bigint_id_stays_a_string(self):
        item = StockTemplateResponse.model_validate(template_payload(
            template_id="9007199254740993", content_amount=Decimal("999999.99"), content_unit="g",
        ))
        self.assertEqual(item.model_dump(mode="json")["content_amount"], 999999.99)
        self.assertEqual(item.model_dump(mode="json")["template_id"], "9007199254740993")

    def test_minimum_content_amount_is_a_json_number_for_both_units(self):
        for unit in ("g", "ml"):
            with self.subTest(unit=unit):
                result = StockTemplateListResponse.model_validate({"items": [template_payload(
                    content_amount=Decimal("0.01"), content_unit=unit,
                )]})
                item = json.loads(result.model_dump_json())["items"][0]
                self.assertIs(type(item["content_amount"]), float)
                self.assertEqual(item["content_amount"], 0.01)
                self.assertEqual(item["content_unit"], unit)

    def test_nullable_fields_are_present_and_null_is_preserved(self):
        payload = template_payload(category_minor_code=None, unit_code=None)
        self.assertEqual(StockTemplateResponse.model_validate(payload).model_dump(), payload)
        for field in payload:
            missing = payload.copy()
            del missing[field]
            with self.subTest(field=field), self.assertRaises(ValidationError):
                StockTemplateResponse.model_validate(missing)

    def test_invalid_ids_required_strings_and_content_are_rejected(self):
        cases = {
            "template_id": [501, None, "", "abc"], "name": [None, 1],
            "category_major_code": [None, 1], "category_minor_code": [1], "unit_code": [1],
            "content_amount": [0, -1, 1000000, float("inf"), True, "70"],
            "content_unit": ["kg", 1],
        }
        for field, values in cases.items():
            for value in values:
                payload = template_payload(content_amount=70.0, content_unit="g")
                payload[field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    StockTemplateResponse.model_validate(payload)

    def test_content_pair_and_list_shape(self):
        for changes in ({"content_amount": 70.0}, {"content_unit": "g"}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                StockTemplateResponse.model_validate(template_payload(**changes))
        for payload in ({}, {"items": None}, {"items": {}}, {"items": [], "household_id": "1"}):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                StockTemplateListResponse.model_validate(payload)

    def test_only_documented_fields_are_exposed_and_codes_are_not_fixed(self):
        payload = template_payload(category_major_code="future_major", category_minor_code="future_minor")
        self.assertEqual(StockTemplateResponse.model_validate(payload).model_dump(), payload)
        for field in ("id", "category_id", "household_id", "code", "input_method"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                StockTemplateResponse.model_validate({**payload, field: "1"})


class StockTemplatesServiceFailureTests(unittest.TestCase):
    def test_db_failure_propagates_without_empty_list_fallback_or_writes(self):
        db = mock.Mock(spec=Session)
        db.execute.side_effect = OperationalError("test query", {}, Exception("test DB failure"))
        with self.assertRaises(OperationalError):
            StockTemplatesService(db).list_templates()
        db.add.assert_not_called()
        db.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
