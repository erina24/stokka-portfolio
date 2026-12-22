"""Public detail contract; Firebase and service are synthetic mocks."""

import importlib
import http.client
import io
import logging
import socket
import threading
import time
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth
from sqlalchemy.exc import OperationalError

from core import auth
from schemas.recipe_search import RecipeSearchRecipe
from services.recipe_detail_service import RecipeMasterDetail

with mock.patch.dict(os.environ, {
    "DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused",
    "REDIS_URL": "redis://localhost:6379/0",
}):
    main = importlib.import_module("main")
    from routers import recipe_detail


def master():
    recipe = RecipeSearchRecipe(
        id="1", code="not-an-api-id", name="テスト料理", servings=2, cook_minutes=0,
        steps=["  手順を保持  "], can_be_main_meal=True, cooking_method="非加熱",
        uses_fire=False, uses_microwave=False, uses_cooking_water=False, cooking_water_ml=0,
        has_staple=True, has_protein=False, has_vegetable=False, note=None, ingredients=[], tags=[],
    )
    return RecipeMasterDetail(recipe, (), ())


class RecipeDetailHttpTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, raise_server_exceptions=True)
        self.addCleanup(self.client.close)
        self.service = mock.Mock()
        self.service.get_public.return_value = {
            "recipe_id": "1", "name": "テスト料理", "cooking_minutes": 0, "servings": 2,
            "cooking_method": "非加熱", "cooking_water_ml": 0, "ingredients": [], "steps": ["手順"],
            "note": None, "can_be_main_meal": True, "uses_fire": False, "uses_microwave": False,
            "uses_cooking_water": False, "tags": [], "alternatives": [], "suggestion": None,
        }
        self.db = mock.Mock()
        patcher = mock.patch.dict(main.app.dependency_overrides, {
            recipe_detail.get_recipe_detail_db: lambda: self.db,
            recipe_detail.get_recipe_detail_service: lambda: self.service,
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(auth, "verify_token", return_value={"uid": "detail-test-user"})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(recipe_detail.logger, "disabled", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.headers = {"Authorization": "Bearer synthetic-token"}

    def test_normal_main_app_route_and_master_has_no_suggestion(self):
        response = self.client.get("/v1/recipes/1", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["suggestion"])
        self.service.get_public.assert_called_once_with("1", user_uid="detail-test-user", suggestion_id=None)

    def test_auth_errors_are_401_and_503_without_service_access(self):
        self.assertEqual(self.client.get("/v1/recipes/1").status_code, 401)
        for error, status in ((ValueError("synthetic"), 401),
                              (firebase_auth.CertificateFetchError("synthetic", None), 503)):
            with mock.patch.object(auth, "verify_token", side_effect=error):
                result = self.client.get("/v1/recipes/1", headers=self.headers)
                self.assertEqual(result.status_code, status)
        self.service.get_public.assert_not_called()

    def test_invalid_ids_are_common_422_with_correct_field(self):
        for bad in ("abc", "0", "01", "-1", "9223372036854775808", "1.0"):
            for path, field in ((f"/v1/recipes/{bad}", "recipe_id"),
                                (f"/v1/recipes/1?suggestion_id={bad}", "suggestion_id")):
                with self.subTest(path=path):
                    response = self.client.get(path, headers=self.headers)
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
                    self.assertIn(field, [d["field"] for d in response.json()["error"]["details"]])
        result = self.client.get("/v1/recipes/1?suggestion_id=", headers=self.headers)
        self.assertEqual(result.status_code, 422)
        self.service.get_public.assert_not_called()

    def test_bigint_max_is_passed_as_string_and_query_is_not_ignored(self):
        response = self.client.get("/v1/recipes/9223372036854775807?suggestion_id=2", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.service.get_public.assert_called_once_with("9223372036854775807", user_uid="detail-test-user",
                                                       suggestion_id="2")

    def test_db_failure_is_handled_before_uvicorn_and_does_not_expose_values(self):
        self.service.get_public.side_effect = OperationalError("SECRET_SQL", {"x": "PRIVATE_VALUE"},
                                                              Exception("PRIVATE_DATA"))
        with self.assertLogs("routers.recipe_detail", level="ERROR") as logs:
            response = self.client.get("/v1/recipes/1", headers=self.headers)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
        for private in ("SECRET_SQL", "PRIVATE_VALUE", "PRIVATE_DATA"):
            self.assertNotIn(private, response.text + str(logs.output))

    def test_session_cleanup_failure_is_sanitized(self):
        def broken_session():
            try:
                yield self.db
            finally:
                raise OperationalError("PRIVATE_SQL", {}, Exception("PRIVATE_CLOSE"))
        with mock.patch.object(recipe_detail, "get_db", broken_session):
            dependency = recipe_detail.get_recipe_detail_db()
            next(dependency)
            from core.errors import ApiException
            with self.assertLogs("routers.recipe_detail", level="ERROR"), self.assertRaises(ApiException) as error:
                next(dependency)
            self.assertEqual(error.exception.status_code, 500)
            self.assertNotIn("PRIVATE", error.exception.message)

    def test_http_session_close_failure_is_500_before_response_is_sent(self):
        def broken_session():
            try:
                yield self.db
            finally:
                raise OperationalError("PRIVATE_SQL", {}, Exception("PRIVATE_CLOSE"))
        overrides = main.app.dependency_overrides
        originals = overrides.copy()
        overrides.pop(recipe_detail.get_recipe_detail_service, None)
        overrides.pop(recipe_detail.get_recipe_detail_db, None)
        try:
            with mock.patch.object(recipe_detail, "get_db", broken_session), mock.patch.object(
                recipe_detail, "RecipeDetailPublicService", return_value=self.service,
            ), self.assertLogs("routers.recipe_detail", level="ERROR") as logs:
                response = self.client.get("/v1/recipes/1", headers=self.headers)
            self.assertEqual(response.status_code, 500)
            self.assertNotIn("PRIVATE", response.text + str(logs.output))
        finally:
            overrides.clear()
            overrides.update(originals)

    def test_real_uvicorn_handles_query_and_close_errors_without_private_logs(self):
        import uvicorn
        for phase in ("query", "close"):
            with self.subTest(phase=phase):
                error = OperationalError("SYNTHETIC_SECRET_SQL", {"uid": "SYNTHETIC_PRIVATE_VALUE"},
                                         Exception("SYNTHETIC_PRIVATE_DRIVER"))
                def session():
                    try:
                        yield self.db
                    finally:
                        if phase == "close":
                            raise error
                self.service.get_public.side_effect = error if phase == "query" else None
                overrides = main.app.dependency_overrides
                originals = overrides.copy()
                overrides.pop(recipe_detail.get_recipe_detail_service, None)
                overrides.pop(recipe_detail.get_recipe_detail_db, None)
                logs = io.StringIO()
                handler = logging.StreamHandler(logs)
                loggers = [logging.getLogger(name) for name in (
                    "uvicorn.error", "uvicorn.access", "routers.recipe_detail",
                )]
                logger_states = [(logger, logger.handlers[:], logger.level, logger.propagate, logger.disabled)
                                 for logger in loggers]
                for logger in loggers:
                    logger.handlers, logger.level, logger.propagate, logger.disabled = [handler], logging.INFO, False, False
                sock = socket.socket()
                sock.bind(("127.0.0.1", 0))
                sock.listen(32)
                port = sock.getsockname()[1]
                server = uvicorn.Server(uvicorn.Config(main.app, log_config=None, access_log=True))
                thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                try:
                    with mock.patch.object(recipe_detail, "get_db", session), mock.patch.object(
                        recipe_detail, "RecipeDetailPublicService", return_value=self.service,
                    ):
                        thread.start()
                        deadline = time.monotonic() + 5
                        while not server.started and thread.is_alive() and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertTrue(server.started)
                        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        try:
                            connection.request("GET", "/v1/recipes/1", headers=self.headers)
                            response = connection.getresponse()
                            body = response.read().decode()
                            self.assertEqual(response.status, 500, body)
                        finally:
                            connection.close()
                finally:
                    server.should_exit = True
                    if thread.ident is not None:
                        thread.join(5)
                    sock.close()
                    for logger, handlers, level, propagate, disabled in logger_states:
                        logger.handlers, logger.level, logger.propagate, logger.disabled = handlers, level, propagate, disabled
                    overrides.clear()
                    overrides.update(originals)
                self.assertFalse(thread.is_alive())
                captured = logs.getvalue() + body
                self.assertIn("500", captured)  # Positive control: access logging is on.
                self.assertIn("Recipe detail read failed", captured)
                for private in ("SYNTHETIC_SECRET_SQL", "SYNTHETIC_PRIVATE_VALUE", "SYNTHETIC_PRIVATE_DRIVER", "Traceback"):
                    self.assertNotIn(private, captured)

    def test_openapi_keeps_completion_and_has_numeric_nullable_amounts(self):
        schema = self.client.get("/openapi.json").json()
        self.assertIn("get", schema["paths"]["/v1/recipes/{recipe_id}"])
        self.assertIn("post", schema["paths"]["/v1/recipes/{recipe_id}/complete"])
        amount = schema["components"]["schemas"]["RecipeDetailIngredient"]["properties"]["amount"]
        self.assertEqual({entry["type"] for entry in amount["anyOf"]}, {"number", "null"})
        ingredient = schema["components"]["schemas"]["RecipeDetailIngredient"]
        self.assertIn("amount", ingredient["required"])

    def test_snapshot_openapi_nullable_numeric_and_shared_additional_ingredient(self):
        response = self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        models = response.json()["components"]["schemas"]
        context = models["RecipeSuggestionContext"]
        for field in ("member_ids", "additional_ingredients", "shortages", "cooking_water_ml"):
            self.assertIn(field, context["required"])
            self.assertIn({"type": "null"}, context["properties"][field]["anyOf"])
        additional = context["properties"]["additional_ingredients"]["anyOf"][0]
        self.assertEqual(additional["items"]["$ref"], "#/components/schemas/AdditionalIngredient")
        self.assertEqual(set(models["AdditionalIngredient"]["required"]), {"name", "quantity_text"})
        water = context["properties"]["cooking_water_ml"]["anyOf"][0]
        self.assertEqual(water["type"], "number")
        shortage = models["RecipeDetailShortage"]["properties"]["missing_quantity"]
        self.assertEqual(shortage["anyOf"][0]["type"], "number")


if __name__ == "__main__":
    unittest.main()
