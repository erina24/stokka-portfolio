"""Stock-options response and service failures; no HTTP/auth contract is added."""

from copy import deepcopy
import unittest
from unittest import mock

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from schemas.stock_options import StockOptionsResponse
from services.stock_options_service import StockOptionsService


def options_payload():
    return {
        "major_categories": [{"code": "fish", "label": "魚"}],
        "minor_categories": [{"code": "canned_fish", "major_code": "fish", "label": "魚の缶詰"}],
        "units": [{"code": "can", "label": "缶"}],
        "storage_locations": [{"code": "pantry", "label": "パントリー"}],
    }


class StockOptionsResponseTests(unittest.TestCase):
    def test_api_example_round_trips_without_db_fields(self):
        payload = options_payload()
        result = StockOptionsResponse.model_validate(payload)
        self.assertEqual(result.model_dump(mode="json"), payload)

    def test_four_arrays_are_required_and_reject_null_or_wrong_type(self):
        for field in options_payload():
            missing = options_payload()
            del missing[field]
            with self.subTest(field=field, missing=True), self.assertRaises(ValidationError):
                StockOptionsResponse.model_validate(missing)
            for value in (None, {}, "not-an-array"):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    StockOptionsResponse.model_validate({**options_payload(), field: value})

    def test_empty_arrays_are_representable_without_invented_defaults(self):
        # This is a schema capability, not a decision about an empty DB's HTTP response.
        payload = dict.fromkeys(options_payload(), [])
        self.assertEqual(StockOptionsResponse.model_validate(payload).model_dump(), payload)

    def test_item_fields_are_required_strings(self):
        for group, items in options_payload().items():
            for field in items[0]:
                missing = options_payload()
                del missing[group][0][field]
                with self.subTest(group=group, field=field, missing=True), self.assertRaises(ValidationError):
                    StockOptionsResponse.model_validate(missing)
                for value in (None, 123, True, []):
                    invalid = options_payload()
                    invalid[group][0][field] = value
                    with self.subTest(group=group, field=field, value=value), self.assertRaises(ValidationError):
                        StockOptionsResponse.model_validate(invalid)

    def test_internal_and_household_fields_are_not_in_the_contract(self):
        for field in ("household_id", "items", "id"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                StockOptionsResponse.model_validate({**options_payload(), field: "1"})
        for group in options_payload():
            invalid = options_payload()
            invalid[group][0]["id"] = "1"
            with self.subTest(group=group), self.assertRaises(ValidationError):
                StockOptionsResponse.model_validate(invalid)

    def test_future_codes_names_and_category_counts_are_not_fixed(self):
        payload = options_payload()
        for size in (1, 27, 36, 40):
            future = deepcopy(payload)
            future["major_categories"] = [{"code": "future_major", "label": "将来の分類"}]
            future["minor_categories"] = [
                {"code": f"future_{i}", "major_code": "future_major", "label": f"分類{i}"}
                for i in range(size)
            ]
            with self.subTest(size=size):
                self.assertEqual(StockOptionsResponse.model_validate(future).model_dump(), future)


class StockOptionsServiceFailureTests(unittest.TestCase):
    def test_db_errors_propagate_instead_of_becoming_empty_or_fixed_options(self):
        # The router uses the existing common 500 handler. No new
        # HTTP status or household-initialization requirement is defined here.
        for completed_queries in range(4):
            db = mock.Mock(spec=Session)
            empty = mock.Mock()
            empty.mappings.return_value = []
            failure = OperationalError("test query", {}, Exception("test DB failure"))
            db.execute.side_effect = [empty] * completed_queries + [failure]
            with self.subTest(completed_queries=completed_queries), self.assertRaises(OperationalError):
                StockOptionsService(db).get_options()


if __name__ == "__main__":
    unittest.main()
