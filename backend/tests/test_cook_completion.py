"""「作った」API の入力チェックとハッシュ(DB なしで動く・#135)"""

import unittest

from pydantic import ValidationError

from schemas.cook_completion import CookCompleteRequest
from services.cook_completion_service import recipe_database_id, request_hash


def body(**changes) -> dict:
    return {
        "suggestion_id": "601",
        "idempotency_key": "cook-0001",
        "expected_stock_versions": [{"stock_id": "101", "version": 1}, {"stock_id": "102", "version": 3}],
        "bulk_remaining_updates": [{"stock_id": "102", "remaining_level": "half"}],
        **changes,
    }


class CookCompleteRequestTests(unittest.TestCase):
    def test_accepts_api_design_example(self):
        request = CookCompleteRequest.model_validate(body())
        self.assertEqual(request.suggestion_id, "601")
        self.assertEqual(request.bulk_remaining_updates[0].remaining_level, "half")

    def test_rejects_contradictions_and_wrong_types(self):
        cases = {
            "数値のID": body(suggestion_id=601),
            "0から始まるID": body(suggestion_id="0601"),
            "数値の在庫ID": body(expected_stock_versions=[{"stock_id": 101, "version": 1}]),
            "文字のversion": body(expected_stock_versions=[{"stock_id": "101", "version": "1"}]),
            "version 0": body(expected_stock_versions=[{"stock_id": "101", "version": 0}]),
            "同じ在庫が2回": body(expected_stock_versions=[{"stock_id": "101", "version": 1}] * 2,
                               bulk_remaining_updates=[]),
            "同じ大袋が2回": body(bulk_remaining_updates=[{"stock_id": "102", "remaining_level": "half"}] * 2),
            "大袋の version がない": body(bulk_remaining_updates=[{"stock_id": "999", "remaining_level": "low"}]),
            "ちがう残量": body(bulk_remaining_updates=[{"stock_id": "102", "remaining_level": "few"}]),
            "空のキー": body(idempotency_key=""),
            "長すぎるキー": body(idempotency_key="k" * 101),
            "空白のあるキー": body(idempotency_key="cook 1"),
            "知らない項目": body(household_id="1"),
            "versionなし": {k: v for k, v in body().items() if k != "expected_stock_versions"},
            "多すぎる在庫": body(expected_stock_versions=[{"stock_id": str(n), "version": 1} for n in range(1, 52)],
                              bulk_remaining_updates=[]),
            "bigint をこえるID": body(suggestion_id="9223372036854775808"),
        }
        for name, data in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValidationError):
                    CookCompleteRequest.model_validate(data)

    def test_omitted_bulk_updates_default_to_empty(self):
        data = body(bulk_remaining_updates=[])
        del data["bulk_remaining_updates"]
        self.assertEqual(CookCompleteRequest.model_validate(data).bulk_remaining_updates, [])


class RequestHashTests(unittest.TestCase):
    def test_order_does_not_change_the_hash(self):
        a = CookCompleteRequest.model_validate(body())
        b = CookCompleteRequest.model_validate(body(expected_stock_versions=list(reversed(body()["expected_stock_versions"]))))
        self.assertEqual(request_hash(1, a), request_hash(1, b))

    def test_any_content_change_changes_the_hash(self):
        base = request_hash(1, CookCompleteRequest.model_validate(body()))
        changed = [
            request_hash(2, CookCompleteRequest.model_validate(body())),
            request_hash(1, CookCompleteRequest.model_validate(body(suggestion_id="602"))),
            request_hash(1, CookCompleteRequest.model_validate(
                body(expected_stock_versions=[{"stock_id": "101", "version": 2}, {"stock_id": "102", "version": 3}]))),
            request_hash(1, CookCompleteRequest.model_validate(
                body(bulk_remaining_updates=[{"stock_id": "102", "remaining_level": "low"}]))),
        ]
        for value in changed:
            self.assertNotEqual(base, value)

    def test_key_itself_is_not_part_of_the_hash(self):
        # キーは「どの操作か」、ハッシュは「何を送ったか」
        self.assertEqual(request_hash(1, CookCompleteRequest.model_validate(body())),
                         request_hash(1, CookCompleteRequest.model_validate(body(idempotency_key="other"))))


class RecipeIdTests(unittest.TestCase):
    def test_converts_or_returns_none(self):
        self.assertEqual(recipe_database_id("901"), 901)
        self.assertEqual(recipe_database_id("000901"), 901)
        self.assertIsNone(recipe_database_id("9223372036854775808"))
        self.assertIsNone(recipe_database_id("0" * 5000 + "1" * 20))
