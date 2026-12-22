"""Public GET contracts; synthetic authentication and read service only."""

import json
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from tests.test_meal_suggestions import main
from core import auth
from core.errors import ApiException
from routers import meal_suggestions
from schemas.saved_meals import SavedTodayResponse, SavedPlanResponse


class SavedMealHttpTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app, raise_server_exceptions=True)
        self.addCleanup(self.client.close)
        self.service = mock.Mock()
        self.service.get_today.return_value = SavedTodayResponse(status="not_created", proposal=None)
        self.service.get_plan.return_value = SavedPlanResponse(status="not_created", proposal=None)
        patcher = mock.patch.dict(
            main.app.dependency_overrides,
            {
                meal_suggestions.get_saved_meal_service: lambda: self.service,
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(auth, "verify_token", return_value={"uid": "saved-get-test"})
        self.verify = patcher.start()
        self.addCleanup(patcher.stop)
        self.headers = {"Authorization": "Bearer synthetic-get-token"}

    def test_today_and_each_plan_mode_have_real_get_routes_without_generation(self):
        with (
            mock.patch("services.meal_agent.MealAgentService.generate", side_effect=AssertionError("AI forbidden")),
            mock.patch("services.usage_service.reserve", side_effect=AssertionError("quota forbidden")),
        ):
            response = self.client.get("/v1/meal-suggestions", headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"status": "not_created", "proposal": None})
            self.assertEqual(response.headers["cache-control"], "no-store")
            for mode in ("normal", "no_fire", "no_cooking_water"):
                result = self.client.get("/v1/meal-plans?mode=" + mode, headers=self.headers)
                self.assertEqual(result.status_code, 200)
                self.service.get_plan.assert_called_with(mock.ANY, mode=mode)
            self.assertEqual(self.client.get("/v1/meal-plans", headers=self.headers).status_code, 200)
            self.service.get_plan.assert_called_with(mock.ANY, mode="normal")
        self.assertEqual(self.service.get_today.call_args.args[0].uid, "saved-get-test")

    def test_auth_missing_invalid_and_service_unavailable_stop_before_reads(self):
        for path in ("/v1/meal-suggestions", "/v1/meal-plans"):
            self.assertEqual(self.client.get(path).status_code, 401)
            for error, status in (
                (ValueError("synthetic"), 401),
                (firebase_auth.CertificateFetchError("synthetic", None), 503),
            ):
                with mock.patch.object(auth, "verify_token", side_effect=error):
                    response = self.client.get(path, headers=self.headers)
                    self.assertEqual(response.status_code, status)
        self.service.get_today.assert_not_called()
        self.service.get_plan.assert_not_called()

    def test_invalid_queries_are_common_422_and_cannot_select_another_household(self):
        for path in (
            "/v1/meal-plans?mode=invalid",
            "/v1/meal-plans?mode=",
            "/v1/meal-plans?days=7",
            "/v1/meal-plans?household_id=2",
            "/v1/meal-suggestions?mode=no_fire",
            "/v1/meal-suggestions?household_id=2",
        ):
            with self.subTest(path=path):
                response = self.client.get(path, headers=self.headers)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.service.get_today.assert_not_called()
        self.service.get_plan.assert_not_called()

    def test_existing_account_and_expiry_errors_are_preserved(self):
        for status, code in ((404, "ACCOUNT_NOT_INITIALIZED"), (409, "SUGGESTION_EXPIRED")):
            for path, method in (
                ("/v1/meal-suggestions", self.service.get_today),
                ("/v1/meal-plans", self.service.get_plan),
            ):
                method.side_effect = ApiException(status, code, "定型メッセージ")
                response = self.client.get(path, headers=self.headers)
                self.assertEqual((response.status_code, response.json()["error"]["code"]), (status, code))

    def test_unhandled_db_or_projection_errors_are_safe_500_not_ai_errors(self):
        for error in (
            OperationalError("PRIVATE_SQL", {"p": "PRIVATE_PARAMETER"}, Exception("PRIVATE_CAUSE")),
            ValueError("PRIVATE_PROJECTION"),
        ):
            for path, method in (
                ("/v1/meal-suggestions", self.service.get_today),
                ("/v1/meal-plans", self.service.get_plan),
            ):
                method.side_effect = error
                response = self.client.get(path, headers=self.headers)
                self.assertEqual(
                    (response.status_code, response.json()["error"]["code"]), (500, "INTERNAL_SERVER_ERROR")
                )
                self.assertNotIn("PRIVATE_", response.text)

    def test_openapi_has_nullable_proposal_and_counts_without_adding_post_fields(self):
        spec = self.client.get("/openapi.json").json()
        for path in ("/v1/meal-suggestions", "/v1/meal-plans"):
            self.assertIn("get", spec["paths"][path])
            self.assertIn("post", spec["paths"][path])
        schemas = spec["components"]["schemas"]
        self.assertIn({"type": "null"}, schemas["SavedTodayResponse"]["properties"]["proposal"]["anyOf"])
        for name in ("SavedTodayMeal", "SavedPlannedMeal"):
            self.assertIn("age_group_counts", schemas[name]["required"])
            self.assertIn({"type": "null"}, schemas[name]["properties"]["age_group_counts"]["anyOf"])
        self.assertIn("age_group_counts", schemas["SavedAlternative"]["required"])
        for model in (SavedTodayResponse, SavedPlanResponse):
            for body in (
                {"status": "saved", "proposal": None},
                {"status": "not_created", "proposal": {}},
                {"status": "error", "proposal": None},
            ):
                with self.assertRaises(ValidationError):
                    model.model_validate_json(json.dumps(body))
