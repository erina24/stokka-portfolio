"""Shopping public schema/auth/error contracts, without real authentication or DB."""
from datetime import UTC, datetime
from decimal import Decimal
import importlib
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth
from pydantic import ValidationError

from core import auth
from core.errors import ApiException
from schemas.shopping_lists import ShoppingListRequest, ShoppingListResponse


def payload(**changes):
    return dict(status="saved", shopping_list_id="1", days=3, member_count=2,
                total_portion=Decimal("1.8"), calculated_at=datetime(2026, 12, 5, tzinfo=UTC),
                can_recalculate=True, items=[dict(stockpile_group_code="water", stockpile_group_name="水",
                    amount_unit="ml", required_amount=18000, stock_amount=0, shortage_amount=18000,
                    stock_unknown_reasons=[])], unclassified_stocks=[]) | changes


class ShoppingListSchemaTests(unittest.TestCase):
    def test_request_strict_integer_required_and_no_unknown_fields(self):
        for value in ({}, {"days": None}, {"days": True}, {"days": "3"}, {"days": 3.0},
                      {"days": 4}, {"days": 3, "household_id": 1}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                ShoppingListRequest.model_validate(value)
        for days in (3, 7):
            self.assertEqual(ShoppingListRequest(days=days).days, days)

    def test_nullable_fields_are_required_and_unknown_differs_from_zero(self):
        value = payload()
        known = ShoppingListResponse.model_validate(value).model_dump(mode="json")
        self.assertIsInstance(known["total_portion"], float)
        self.assertEqual(known["items"][0]["stock_amount"], 0)
        self.assertEqual(known["items"][0]["stock_unknown_reasons"], [])
        item = value["items"][0] | dict(stock_amount=None, shortage_amount=None,
                                     stock_unknown_reasons=["bulk_remaining", "no_content_amount"])
        unknown = ShoppingListResponse.model_validate(value | {"items": [item]}).model_dump(mode="json")
        self.assertIsNone(unknown["items"][0]["stock_amount"])
        for key in ("stock_amount", "shortage_amount", "stock_unknown_reasons"):
            bad = item.copy()
            del bad[key]
            with self.assertRaises(ValidationError):
                ShoppingListResponse.model_validate(value | {"items": [bad]})

    def test_inconsistent_amounts_and_reasons_rejected(self):
        original = payload()
        for changes in (dict(required_amount=-1), dict(stock_amount=True), dict(shortage_amount=0),
                        dict(stock_amount=None), dict(stock_unknown_reasons=["x"]),
                        dict(stock_amount=None, shortage_amount=None, stock_unknown_reasons=[]),
                        dict(stock_amount=None, shortage_amount=None, stock_unknown_reasons=["x", "x"]),
                        dict(stock_amount=None, shortage_amount=None, stock_unknown_reasons=[""]),
                        dict(stock_amount=None, shortage_amount=None, stock_unknown_reasons=[None]),
                        dict(stock_amount=2**63)):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                ShoppingListResponse.model_validate(original | {"items": [original["items"][0] | changes]})

    def test_not_created_is_not_an_empty_saved_result(self):
        empty = payload(status="not_created", shopping_list_id=None, calculated_at=None, items=[])
        self.assertEqual(ShoppingListResponse.model_validate(empty).items, [])
        for changes in (dict(status="saved"), dict(shopping_list_id="1"), dict(items=payload()["items"]),
                        dict(unclassified_stocks=[dict(stock_id="1", stock_name="未分類")])):
            with self.assertRaises(ValidationError):
                ShoppingListResponse.model_validate(empty | changes)

    def test_timezone_required_and_unknown_reason_codes_preserved(self):
        with self.assertRaises(ValidationError):
            ShoppingListResponse.model_validate(payload(calculated_at=datetime(2026, 12, 5)))
        value = payload()
        value["items"][0].update(stock_amount=None, shortage_amount=None,
                                 stock_unknown_reasons=["future_reason"])
        self.assertEqual(ShoppingListResponse.model_validate(value).items[0].stock_unknown_reasons, ["future_reason"])

    def test_aggregate_schema_enforces_js_safe_integer_on_every_amount(self):
        from schemas.shopping_lists import ShoppingListItemResponse
        maximum = 9007199254740991
        item = payload()["items"][0]
        for changes in (dict(required_amount=maximum, stock_amount=0, shortage_amount=maximum),
                        dict(required_amount=maximum, stock_amount=maximum, shortage_amount=0)):
            result = ShoppingListItemResponse.model_validate(item | changes).model_dump(mode="json")
            self.assertTrue(all(type(result[field]) is int for field in
                                ("required_amount", "stock_amount", "shortage_amount")))
        for field in ("required_amount", "stock_amount", "shortage_amount"):
            changes = (dict(required_amount=maximum, stock_amount=maximum + 1, shortage_amount=0)
                       if field == "stock_amount" else
                       dict(required_amount=maximum + 1, stock_amount=0, shortage_amount=maximum + 1))
            with self.subTest(field=field), self.assertRaises(ValidationError) as caught:
                ShoppingListItemResponse.model_validate(item | changes)
            self.assertTrue(any(error["loc"] == (field,) and error["type"] == "less_than_equal"
                                for error in caught.exception.errors()))
        schema = ShoppingListItemResponse.model_json_schema(mode="serialization")
        self.assertEqual(schema["properties"]["required_amount"]["maximum"], maximum)
        for field in ("stock_amount", "shortage_amount"):
            integer = next(value for value in schema["properties"][field]["anyOf"] if value["type"] == "integer")
            self.assertEqual(integer["maximum"], maximum)
        # IDs are digit strings even above JS's numeric range, never converted to numbers.
        result = ShoppingListResponse.model_validate(payload(shopping_list_id="9223372036854775807",
            unclassified_stocks=[dict(stock_id="9223372036854775807", stock_name="合成データ")])).model_dump(mode="json")
        self.assertEqual(result["shopping_list_id"], "9223372036854775807")


class ShoppingListHTTPTests(unittest.TestCase):
    def setUp(self):
        with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused",
                                         "REDIS_URL": "redis://localhost:6379/0"}):
            self.main = importlib.import_module("main")
        from routers.shopping_lists import get_shopping_list_service
        self.service = mock.Mock()
        self.service.get_response.return_value = ShoppingListResponse.model_validate(payload())
        self.service.recalculate.return_value = self.service.get_response.return_value
        patcher = mock.patch.dict(self.main.app.dependency_overrides,
                                  {get_shopping_list_service: lambda: self.service})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(self.main.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def test_missing_and_invalid_tokens_are_common_401_before_service(self):
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            with mock.patch.object(auth, "verify_token", side_effect=ValueError("synthetic-secret")):
                for method in ("GET", "POST"):
                    response = self.client.request(method, "/v1/shopping-lists", headers=headers,
                                                   json={"days": 3} if method == "POST" else None)
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
                    self.assertNotIn("synthetic-secret", response.text)
        self.service.get_response.assert_not_called()
        self.service.recalculate.assert_not_called()

    def test_auth_service_outage_is_503_not_login_failure(self):
        with mock.patch.object(auth, "verify_token", side_effect=firebase_auth.CertificateFetchError("synthetic", None)):
            for method in ("GET", "POST"):
                response = self.client.request(method, "/v1/shopping-lists", headers={"Authorization": "Bearer test"},
                                               json={"days": 3} if method == "POST" else None)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["error"]["code"], "AUTH_SERVICE_UNAVAILABLE")

    def test_normal_main_wiring_default_days_and_explicit_seven(self):
        with mock.patch.object(auth, "verify_token", return_value={"uid": "synthetic"}):
            self.assertEqual(self.client.get("/v1/shopping-lists", headers={"Authorization": "Bearer test"}).status_code, 200)
            self.assertEqual(self.service.get_response.call_args.args[1], 3)
            self.client.get("/v1/shopping-lists?days=7", headers={"Authorization": "Bearer test"})
            self.assertEqual(self.service.get_response.call_args.args[1], 7)
            self.assertEqual(self.client.post("/v1/shopping-lists", headers={"Authorization": "Bearer test"},
                                              json={"days": 7}).status_code, 200)
            self.assertEqual(self.service.recalculate.call_args.args[1], 7)

    def test_openapi_required_nullable_and_query_integer(self):
        schema = self.client.get("/openapi.json").json()
        query = schema["paths"]["/v1/shopping-lists"]["get"]["parameters"][0]
        self.assertEqual(query["schema"]["type"], "integer")
        response = schema["components"]["schemas"]["ShoppingListResponse"]
        self.assertEqual(set(response["required"]), set(payload()))
        self.assertEqual(response["properties"]["total_portion"]["type"], "number")
        self.assertIn({"type": "null"}, response["properties"]["shopping_list_id"]["anyOf"])

    def test_common_application_errors_preserve_status_and_format(self):
        with mock.patch.object(auth, "verify_token", return_value={"uid": "synthetic"}):
            for status, code in ((404, "ACCOUNT_NOT_INITIALIZED"), (409, "FAMILY_NOT_CONFIGURED"),
                                 (403, "PAID_FEATURE_REQUIRED"), (500, "INTERNAL_SERVER_ERROR")):
                self.service.recalculate.side_effect = ApiException(status, code, "定型メッセージ")
                response = self.client.post("/v1/shopping-lists", headers={"Authorization": "Bearer test"}, json={"days": 3})
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), {"error": {"code": code, "message": "定型メッセージ", "details": []}})
