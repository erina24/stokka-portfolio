"""Issue #127: classification rules; master existence belongs to DB tests."""

import json
import unittest

from pydantic import ValidationError

from schemas.stock import StockCreateRequest, StockPatchRequest, StockResponse
from tests.test_stock_create import bulk_payload, count_payload
from tests.test_stock_response import stock_payload


class StockOtherCategoryTests(unittest.TestCase):
    def test_other_with_minor_allows_omitted_or_null_custom_for_count_and_bulk(self):
        for make in (count_payload, bulk_payload):
            for omit in (False, True):
                payload = make(category_major_code="other", category_minor_code="snacks", category_major_custom=None)
                if omit:
                    payload.pop("category_major_custom")
                with self.subTest(quantity_type=payload["quantity_type"], omit=omit):
                    parsed = StockCreateRequest.model_validate_json(json.dumps(payload))
                    self.assertIsNone(parsed.category_major_custom)
                    self.assertEqual(parsed.category_minor_code, "snacks")
                    self.assertEqual(payload.get("category_major_custom"), None)

    def test_other_without_minor_or_custom_is_invalid_even_if_product_name_exists(self):
        for minor in (None, "omitted"):
            for custom in (None, "omitted"):
                payload = count_payload(name="ジャム", category_major_code="other",
                                        category_minor_code=None, category_major_custom=None)
                if minor == "omitted":
                    payload.pop("category_minor_code")
                if custom == "omitted":
                    payload.pop("category_major_custom")
                with self.subTest(minor=minor, custom=custom), self.assertRaises(ValidationError):
                    StockCreateRequest.model_validate(payload)

    def test_custom_name_is_preserved_and_validated_even_with_minor(self):
        for minor in (None, "snacks"):
            for custom in ("あ", "あ" * 20, "  手入力の分類  "):
                payload = count_payload(category_major_code="other", category_minor_code=minor,
                                        category_major_custom=custom)
                self.assertEqual(StockCreateRequest.model_validate(payload).category_major_custom, custom)
            for custom in ("", " ", "\t\u3000", "あ" * 21, 1, True, []):
                with self.subTest(minor=minor, custom=custom), self.assertRaises(ValidationError):
                    StockCreateRequest.model_validate(count_payload(
                        category_major_code="other", category_minor_code=minor, category_major_custom=custom))

    def test_non_other_still_requires_explicit_null_and_forbids_custom_name(self):
        payload = count_payload()
        payload.pop("category_major_custom")
        with self.assertRaises(ValidationError) as caught:
            StockCreateRequest.model_validate(payload)
        self.assertIn(("category_major_custom",), [error["loc"] for error in caught.exception.errors()])
        for value in ("あ", "任意の分類"):
            with self.assertRaises(ValidationError):
                StockCreateRequest.model_validate(count_payload(category_major_custom=value))

    def test_response_preserves_other_null_and_still_requires_the_key(self):
        body = stock_payload(category_major_code="other", category_minor_code="snacks", category_major_custom=None)
        self.assertEqual(StockResponse.model_validate(body).model_dump(mode="json"), body)
        body.pop("category_major_custom")
        with self.assertRaises(ValidationError):
            StockResponse.model_validate(body)

    def test_patch_omission_retains_custom_and_null_only_clears_with_minor(self):
        current = StockResponse.model_validate(stock_payload(
            category_major_code="other", category_minor_code="snacks", category_major_custom="自由分類"))
        unchanged = StockPatchRequest.model_validate({"expected_version": 1, "quantity": 4},
                                                     context={"current_stock": current})
        self.assertNotIn("category_major_custom", unchanged.model_dump(exclude_unset=True))
        cleared = StockPatchRequest.model_validate({"expected_version": 1, "category_major_custom": None},
                                                   context={"current_stock": current})
        self.assertEqual(cleared.model_dump(exclude_unset=True), {"expected_version": 1, "category_major_custom": None})
        self.assertEqual(current.category_major_custom, "自由分類")
        free_only = StockResponse.model_validate(stock_payload(
            category_major_code="other", category_minor_code=None, category_major_custom="ジャム"))
        with self.assertRaises(ValidationError):
            StockPatchRequest.model_validate({"expected_version": 1, "category_major_custom": None},
                                             context={"current_stock": free_only})

    def test_patch_cannot_clear_both_sources_or_keep_custom_after_major_change(self):
        current = StockResponse.model_validate(stock_payload(
            category_major_code="other", category_minor_code="snacks", category_major_custom=None))
        for changes in ({"category_minor_code": None}, {"category_minor_code": None, "category_major_custom": None}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                StockPatchRequest.model_validate({"expected_version": 1, **changes}, context={"current_stock": current})
        valid = StockPatchRequest.model_validate(
            {"expected_version": 1, "category_minor_code": None, "category_major_custom": "ジャム"},
            context={"current_stock": current})
        self.assertIsNone(valid.category_minor_code)
        current = StockResponse.model_validate(stock_payload(
            category_major_code="other", category_minor_code=None, category_major_custom="ジャム"))
        with self.assertRaises(ValidationError):
            StockPatchRequest.model_validate({"expected_version": 1, "category_major_code": "fish"},
                                             context={"current_stock": current})

    def test_create_schema_expresses_conditional_omission_response_stays_required(self):
        schema = StockCreateRequest.model_json_schema()
        self.assertNotIn("category_major_custom", schema["required"])
        rule = schema["allOf"][0]
        self.assertEqual(rule["if"]["properties"]["category_major_code"], {"const": "other"})
        self.assertEqual(rule["else"]["required"], ["category_major_custom"])
        self.assertIn("category_major_custom", StockResponse.model_json_schema()["required"])


if __name__ == "__main__":
    unittest.main()
