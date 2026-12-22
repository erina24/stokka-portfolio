"""Shared templates through main.app; Firebase verification and DB are mocked."""

import importlib
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from core import auth
from core.errors import INTERNAL_SERVER_ERROR_MESSAGE
from services.stock_templates_service import StockTemplatesService
from tests.test_stock_templates import template_payload


with mock.patch.dict(os.environ, {
    "DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused",
    "REDIS_URL": "redis://localhost:6379/0",
    "CORS_ALLOW_ORIGINS": "http://localhost:3002",
}):
    main = importlib.import_module("main")
    from database import get_db


class StockTemplatesHttpTests(unittest.TestCase):
    def setUp(self):
        self.db = mock.Mock(spec=Session)
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        for patcher in (
            mock.patch.dict(main.app.dependency_overrides, {get_db: lambda: self.db}, clear=True),
            mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": "templates-" + token}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(StockTemplatesService, "list_templates", autospec=True,
                                    return_value={"items": [template_payload()]})
        self.read_templates = patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, token="new"):
        headers = {"Authorization": "Bearer " + token} if token is not None else {}
        return self.client.get("/v1/stock-templates", headers=headers)

    def test_main_app_exposes_get_and_documented_response_schema(self):
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertEqual(set(paths["/v1/stock-templates"]), {"get"})
        schema = paths["/v1/stock-templates"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        self.assertEqual(schema, {"$ref": "#/components/schemas/StockTemplateListResponse"})

    def test_group_keys_are_required_nullable_in_openapi_and_http(self):
        schema = self.client.get("/openapi.json").json()["components"]["schemas"]["StockTemplateResponse"]
        for field in ("stockpile_group_code", "stockpile_group_name"):
            self.assertIn(field, schema["required"])
            self.assertEqual({entry["type"] for entry in schema["properties"][field]["anyOf"]}, {"string", "null"})
            self.assertNotIn("default", schema["properties"][field])
        expected = {"items": [template_payload(stockpile_group_code="future_group", stockpile_group_name="将来グループ"),
                              template_payload(template_id="502", category_minor_code=None)]}
        self.read_templates.return_value = expected
        response = self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), expected)

    def test_count_bulk_and_boolean_flags_are_returned(self):
        expected = {"items": [template_payload(), template_payload(
            template_id="502", quantity_type="bulk", is_recommended=True,
        )]}
        self.read_templates.return_value = expected
        response = self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), expected)

    def test_empty_result_is_200_with_empty_array(self):
        self.read_templates.return_value = {"items": []}
        response = self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": []})

    def test_uninitialized_user_does_not_trigger_household_lookup_or_creation(self):
        from services.account_repository import SqlAccountRepository

        with mock.patch.object(SqlAccountRepository, "find_by_uid", side_effect=AssertionError("unexpected lookup")), \
                mock.patch.object(SqlAccountRepository, "create_if_absent", side_effect=AssertionError("unexpected create")):
            response = self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": [template_payload()]})

    def test_missing_invalid_and_expired_tokens_return_common_401(self):
        response = self.request(token=None)
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
        for error in (ValueError("private invalid token"),
                      firebase_auth.ExpiredIdTokenError("private expired token", None)):
            with self.subTest(error=type(error).__name__), mock.patch.object(auth, "verify_token", side_effect=error):
                response = self.request()
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
                self.assertEqual(response.json()["error"]["details"], [])
                self.assertNotIn("private", response.text)
        self.read_templates.assert_not_called()

    def test_auth_service_failure_returns_common_503(self):
        for error in (firebase_auth.CertificateFetchError("private outage", None),
                      firebase_exceptions.UnavailableError("private outage")):
            with self.subTest(error=type(error).__name__), mock.patch.object(auth, "verify_token", side_effect=error):
                response = self.request()
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.json()["error"]["code"], "AUTH_SERVICE_UNAVAILABLE")
                self.assertEqual(response.json()["error"]["details"], [])
                self.assertNotIn("private", response.text)
        self.read_templates.assert_not_called()

    def test_db_failure_is_safe_500_and_not_an_empty_success(self):
        self.read_templates.side_effect = OperationalError("private template SQL", {}, Exception("private DB address"))
        with mock.patch("core.errors.logger.disabled", False), self.assertLogs("core.errors", level="ERROR") as captured:
            response = self.request()
        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(response.json(), {"error": {
            "code": "INTERNAL_SERVER_ERROR", "message": INTERNAL_SERVER_ERROR_MESSAGE, "details": [],
        }})
        for value in ("private template SQL", "private DB address", "Bearer new"):
            self.assertNotIn(value, response.text)
            self.assertNotIn(value, "\n".join(captured.output))

    def test_invalid_service_response_does_not_get_coerced_into_a_recommendation(self):
        self.read_templates.return_value = {"items": [template_payload(is_recommended="true")]}
        response = self.request()
        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")

    def test_cors_allows_authenticated_get(self):
        response = self.client.options("/v1/stock-templates", headers={
            "Origin": "http://localhost:3002", "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:3002")


if __name__ == "__main__":
    unittest.main()
