"""Real main.app wiring: service mocks and optional PostgreSQL integration."""

import importlib
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth

from core import auth
from schemas.stock import StockResponse
from services.account_repository import InMemoryAccountRepository
from tests.test_stock_create import count_payload
from tests.test_stock_response import stock_payload


# Import the actual entrypoint without reading .env or connecting to services.
with mock.patch.dict(os.environ, {
    "DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused",
    "REDIS_URL": "redis://localhost:6379/0",
    "CORS_ALLOW_ORIGINS": "http://localhost:3002",
}):
    main = importlib.import_module("main")
    from routers import me, stocks


class MainWiringTests(unittest.TestCase):
    def setUp(self):
        self.accounts = InMemoryAccountRepository()
        self.accounts.create_if_absent("wire-user", None)
        self.service = mock.Mock()
        item = StockResponse.model_validate(stock_payload())
        self.service.create.return_value = item
        self.service.list_stocks.return_value = [item]
        self.service.get_stock.return_value = item
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        overrides = {
            stocks.get_db: lambda: None,
            stocks.get_stock_service: lambda: self.service,
            me.get_account_repository: lambda: self.accounts,
        }
        patcher = mock.patch.dict(main.app.dependency_overrides, overrides)
        patcher.start()
        self.addCleanup(patcher.stop)
        for patcher in (
            mock.patch.object(auth, "verify_token", return_value={"uid": "wire-user"}),
            mock.patch.object(stocks, "SqlAccountRepository", return_value=self.accounts),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_openapi_includes_health_and_all_stock_operations(self):
        response = self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        paths = response.json()["paths"]
        self.assertIn("get", paths["/health"])
        self.assertEqual(set(paths["/v1/stocks"]), {"get", "post"})
        self.assertEqual(set(paths["/v1/stocks/{stock_id}"]), {"get", "patch", "delete"})
        self.assertIn("201", paths["/v1/stocks"]["post"]["responses"])
        self.assertEqual(set(paths["/v1/me"]), {"get"})
        self.assertEqual(set(paths["/v1/me/bootstrap"]), {"post"})

    def test_real_entrypoint_serves_patch_and_delete(self):
        updated = StockResponse.model_validate(stock_payload(version=2, quantity=0))
        self.service.patch.return_value = updated
        headers = {"Authorization": "Bearer test-token"}
        response = self.client.patch("/v1/stocks/101", headers=headers,
                                     json={"expected_version": 1, "quantity": 0})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), updated.model_dump(mode="json"))
        response = self.client.delete("/v1/stocks/101", headers=headers)
        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(response.content, b"")

    def test_real_entrypoint_serves_post_list_and_detail(self):
        headers = {"Authorization": "Bearer test-token"}
        created = self.client.post("/v1/stocks", headers=headers, json=count_payload())
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json(), stock_payload())
        self.assertEqual(self.client.get("/v1/stocks", headers=headers).json(), {"items": [stock_payload()]})
        self.assertEqual(self.client.get("/v1/stocks/101", headers=headers).json(), stock_payload())

    def test_missing_token_is_common_401_on_all_stock_routes(self):
        for method, path in (("POST", "/v1/stocks"), ("GET", "/v1/stocks"), ("GET", "/v1/stocks/101"),
                             ("PATCH", "/v1/stocks/101"), ("DELETE", "/v1/stocks/101")):
            response = self.client.request(method, path, json=count_payload() if method == "POST" else None)
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
        self.service.create.assert_not_called()
        self.service.list_stocks.assert_not_called()
        self.service.get_stock.assert_not_called()

    def test_auth_outage_is_common_503(self):
        with mock.patch.object(auth, "verify_token", side_effect=firebase_auth.CertificateFetchError("outage", None)):
            response = self.client.get("/v1/stocks", headers={"Authorization": "Bearer test-token"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "AUTH_SERVICE_UNAVAILABLE")

    def test_validation_uses_existing_common_handler(self):
        response = self.client.post("/v1/stocks", headers={"Authorization": "Bearer test-token"},
                                    json=count_payload(quantity="3"))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(response.json()["error"]["details"][0]["field"], "quantity")
        self.service.create.assert_not_called()

    def test_unexpected_error_uses_safe_common_500(self):
        self.service.list_stocks.side_effect = RuntimeError("internal diagnostic")
        response = self.client.get("/v1/stocks", headers={"Authorization": "Bearer test-token"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
        self.assertNotIn("internal diagnostic", response.text)

    def test_cors_preflight_allows_stock_operations_with_authorization(self):
        for path, method in (("/v1/stocks", "POST"), ("/v1/me/bootstrap", "POST"),
                             ("/v1/stocks/101", "PATCH"), ("/v1/stocks/101", "DELETE")):
            response = self.client.options(path, headers={
                "Origin": "http://localhost:3002", "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "authorization,content-type",
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:3002")

    def test_existing_health_still_reports_success(self):
        with mock.patch.object(main.psycopg, "connect") as connect, mock.patch.object(main.redis.Redis, "from_url"):
            response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "postgres": "ok", "redis": "ok"})
        connect.return_value.__enter__.return_value.execute.assert_called_once_with("SELECT 1")

    def test_existing_health_still_reports_each_connection_failure(self):
        for pg_error, redis_error in ((True, False), (False, True), (True, True)):
            with self.subTest(postgres=pg_error, redis=redis_error):
                with mock.patch.object(main.psycopg, "connect") as pg, mock.patch.object(main.redis.Redis, "from_url") as rd:
                    if pg_error:
                        pg.side_effect = RuntimeError("private postgres detail")
                    if redis_error:
                        rd.side_effect = RuntimeError("private redis detail")
                    response = self.client.get("/health")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {
                    "status": "error", "postgres": "error" if pg_error else "ok",
                    "redis": "error" if redis_error else "ok",
                })
                self.assertNotIn("private", response.text)

    def test_me_bootstrap_and_get_are_registered_on_main_app(self):
        with mock.patch.object(auth, "verify_token", return_value={"uid": "new-wire-user"}):
            headers = {"Authorization": "Bearer test-token"}
            missing = self.client.get("/v1/me", headers=headers)
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(missing.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
            created = self.client.post("/v1/me/bootstrap", headers=headers)
            self.assertEqual(created.status_code, 201, created.text)
            body = created.json()
            self.assertIsInstance(body["user_id"], str)
            self.assertIsInstance(body["household_id"], str)
            self.assertEqual(self.client.get("/v1/me", headers=headers).json(), body)
            repeated = self.client.post("/v1/me/bootstrap", headers=headers)
            self.assertEqual(repeated.status_code, 200)
            self.assertEqual(repeated.json(), body)
            self.assertEqual(self.client.get("/v1/stocks", headers=headers).status_code, 200)

    def test_missing_token_is_common_401_on_me_routes(self):
        for method, path in (("GET", "/v1/me"), ("POST", "/v1/me/bootstrap")):
            response = self.client.request(method, path)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")

    def test_required_settings_are_checked_before_loading_db_routes(self):
        for missing in ("DATABASE_URL", "REDIS_URL"):
            env = {
                "DATABASE_URL": "postgresql://unused@localhost/unused",
                "REDIS_URL": "redis://localhost:6379/0",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            env[missing] = " "
            result = subprocess.run(
                [sys.executable, "-c", "import main"], cwd=Path(main.__file__).parent,
                env=env, capture_output=True, text=True, check=False,
            )
            with self.subTest(setting=missing):
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("RuntimeError", result.stderr)
                self.assertIn(missing, result.stderr)
                self.assertNotIn("ArgumentError", result.stderr)

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL がないのでスキップ")
    def test_main_app_persists_and_reloads_stock_with_real_database(self):
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine, delete, select
        from sqlalchemy.engine import make_url
        from sqlalchemy.orm import Session
        from uuid import uuid4

        from models import Household, User
        from services.account_repository import SqlAccountRepository

        test_url = os.environ["TEST_DATABASE_URL"]
        engine = create_engine(make_url(test_url).set(drivername="postgresql+psycopg"))
        self.addCleanup(engine.dispose)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": test_url}):
            command.upgrade(config, "head")
        uid = "main-wire-" + uuid4().hex

        def get_test_db():
            with Session(engine) as db:
                yield db

        try:
            # Use the production app and actual stock/account/DB dependencies.
            with mock.patch.dict(main.app.dependency_overrides, {stocks.get_db: get_test_db}, clear=True), \
                    mock.patch.object(stocks, "SqlAccountRepository", SqlAccountRepository), \
                    mock.patch.object(auth, "verify_token", return_value={"uid": uid}):
                headers = {"Authorization": "Bearer test-token"}
                initialized = self.client.post("/v1/me/bootstrap", headers=headers)
                self.assertEqual(initialized.status_code, 201, initialized.text)
                self.assertEqual(self.client.get("/v1/me", headers=headers).json(), initialized.json())
                created = self.client.post("/v1/stocks", headers=headers, json=count_payload())
                self.assertEqual(created.status_code, 201, created.text)
                body = created.json()
                self.assertEqual(self.client.get("/v1/stocks", headers=headers).json(), {"items": [body]})
                self.assertEqual(self.client.get("/v1/stocks/" + body["id"], headers=headers).json(), body)
                path = "/v1/stocks/" + body["id"]
                patched = self.client.patch(path, headers=headers, json={"expected_version": 1, "quantity": 0})
                self.assertEqual(patched.status_code, 200, patched.text)
                self.assertEqual(patched.json(), {**body, "quantity": 0, "version": 2})
                self.assertEqual(self.client.get(path, headers=headers).json(), patched.json())
                deleted = self.client.delete(path, headers=headers)
                self.assertEqual(deleted.status_code, 204, deleted.text)
                self.assertEqual(deleted.content, b"")
                self.assertEqual(self.client.get("/v1/stocks", headers=headers).json(), {"items": []})
                self.assertEqual(self.client.get(path, headers=headers).status_code, 404)
        finally:
            with Session(engine) as db:
                household_id = db.scalar(select(User.household_id).where(User.firebase_uid == uid))
                if household_id is not None:
                    db.execute(delete(Household).where(Household.id == household_id))
                db.commit()


if __name__ == "__main__":
    unittest.main()
