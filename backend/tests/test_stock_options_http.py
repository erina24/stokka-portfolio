"""Stock options through the real main.app; token verification and service mocked."""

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
from schemas.stock_options import StockOptionsResponse
from services.stock_options_service import StockOptionsService
from tests.test_stock_options import options_payload


with mock.patch.dict(os.environ, {
    "DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused",
    "REDIS_URL": "redis://localhost:6379/0",
    "CORS_ALLOW_ORIGINS": "http://localhost:3002",
}):
    main = importlib.import_module("main")
    from database import get_db


class StockOptionsHttpTests(unittest.TestCase):
    def setUp(self):
        self.db = mock.Mock(spec=Session)
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        for patcher in (
            mock.patch.dict(main.app.dependency_overrides, {get_db: lambda: self.db}, clear=True),
            mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": "options-" + token}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(StockOptionsService, "get_options", autospec=True,
                                    return_value=StockOptionsResponse.model_validate(options_payload()))
        self.read_options = patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, token="new"):
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        return self.client.get("/v1/stock-options", headers=headers)

    def test_openapi_and_200_response_use_the_existing_schema(self):
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertEqual(set(paths["/v1/stock-options"]), {"get"})
        self.assertEqual(paths["/v1/stock-options"]["get"]["responses"]["200"]["content"]
                         ["application/json"]["schema"], {"$ref": "#/components/schemas/StockOptionsResponse"})
        response = self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), options_payload())
        self.read_options.assert_called_once()

    def test_uninitialized_user_does_not_trigger_account_or_household_lookup(self):
        from services.account_repository import SqlAccountRepository

        with mock.patch.object(SqlAccountRepository, "find_by_uid", side_effect=AssertionError("unexpected lookup")), \
                mock.patch.object(SqlAccountRepository, "create_if_absent", side_effect=AssertionError("unexpected create")):
            response = self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), options_payload())

    def test_missing_invalid_and_expired_token_return_common_401(self):
        response = self.request(token=None)
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
        for failure in (ValueError("invalid test token"), firebase_auth.ExpiredIdTokenError("expired test token", None)):
            with self.subTest(error=type(failure).__name__), mock.patch.object(auth, "verify_token", side_effect=failure):
                response = self.request()
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
        self.read_options.assert_not_called()

    def test_firebase_failures_return_common_503_without_querying_options(self):
        for failure in (firebase_auth.CertificateFetchError("test outage", None),
                        firebase_exceptions.UnavailableError("test outage")):
            with self.subTest(error=type(failure).__name__), mock.patch.object(auth, "verify_token", side_effect=failure):
                response = self.request()
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.json()["error"]["code"], "AUTH_SERVICE_UNAVAILABLE")
                self.assertEqual(response.json()["error"]["details"], [])
        self.read_options.assert_not_called()

    def test_db_failure_uses_common_500_without_response_or_log_disclosure(self):
        self.read_options.side_effect = OperationalError("test private SQL", {}, Exception("test private connection"))
        # Alembic's logging setup can disable existing loggers in the full
        # suite. Enable this logger only while testing its disclosure policy.
        with mock.patch("core.errors.logger.disabled", False), self.assertLogs("core.errors", level="ERROR") as captured:
            response = self.request()
        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(response.json(), {"error": {
            "code": "INTERNAL_SERVER_ERROR", "message": INTERNAL_SERVER_ERROR_MESSAGE, "details": [],
        }})
        for private in ("test private SQL", "test private connection", "Bearer new"):
            self.assertNotIn(private, response.text)
            self.assertNotIn(private, "\n".join(captured.output))

    def test_cors_allows_authenticated_get(self):
        response = self.client.options("/v1/stock-options", headers={
            "Origin": "http://localhost:3002", "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:3002")


if __name__ == "__main__":
    unittest.main()
