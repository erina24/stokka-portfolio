"""POST/GET HTTP contracts. Authentication/account/stock persistence are mocked."""

import os
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth
from sqlalchemy.exc import OperationalError

from core import auth
from core.errors import ApiException, register_error_handlers
from schemas.stock import StockResponse
from services.account_repository import InMemoryAccountRepository
from tests.test_stock_create import bulk_payload, count_payload
from tests.test_stock_response import stock_payload

# Only a syntactically valid URL is needed to import the DB dependency.
with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused"}):
    from routers import stocks


def make_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(stocks.router)
    return app


class StockHttpTests(unittest.TestCase):
    def setUp(self):
        self.accounts = InMemoryAccountRepository()
        self.a, _ = self.accounts.create_if_absent("uid-a", None)
        self.b, _ = self.accounts.create_if_absent("uid-b", None)
        self.service = mock.Mock()
        self.service.create.return_value = StockResponse.model_validate(stock_payload())
        self.service.list_stocks.return_value = []
        self.service.get_stock.return_value = None
        app = make_app()
        app.dependency_overrides[stocks.get_db] = lambda: None
        app.dependency_overrides[stocks.get_stock_service] = lambda: self.service
        self.client = TestClient(app, raise_server_exceptions=False)
        for patcher in (
            mock.patch.object(stocks, "SqlAccountRepository", return_value=self.accounts),
            mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": "uid-" + token}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def request(self, method, path="/v1/stocks", token="a", **kwargs):
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        return self.client.request(method, path, headers=headers, **kwargs)

    def test_registration_source_validation_uses_common_field_errors(self):
        for changes, field in (({"input_method": None}, "input_method"),
                               ({"input_method": "voice"}, "input_method"),
                               ({"input_method": "template"}, "template_id"),
                               ({"input_method": "template", "template_id": 501}, "template_id"),
                               ({"input_method": "template", "template_id": "1\n"}, "template_id"),
                               ({"input_method": "photo", "template_id": "501"}, "template_id")):
            with self.subTest(changes=changes):
                response = self.request("POST", json=count_payload(**changes))
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
                self.assertIn(field, [d["field"] for d in response.json()["error"]["details"]])
        self.service.create.assert_not_called()

    def test_post_passes_registration_source_to_service_and_response(self):
        body = stock_payload(input_method="template", template_id="501")
        self.service.create.return_value = StockResponse.model_validate(body)
        response = self.request("POST", json=count_payload(input_method="template", template_id="501"))
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json(), body)
        request = self.service.create.call_args.args[1]
        self.assertEqual((request.input_method, request.template_id), ("template", "501"))

    def test_patch_rejects_registration_fields_even_null_or_unchanged(self):
        for changes in ({"input_method": "manual"}, {"input_method": None},
                        {"template_id": "501"}, {"template_id": None}):
            with self.subTest(changes=changes):
                response = self.request("PATCH", "/v1/stocks/101", json={"expected_version": 1, **changes})
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["details"][0]["field"], next(iter(changes)))
        self.service.patch.assert_not_called()

    def test_post_returns_201_and_existing_stock_contract(self):
        response = self.request("POST", json=count_payload())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), stock_payload())
        household_id, request = self.service.create.call_args.args
        self.assertEqual(household_id, self.a.household_id)
        self.assertEqual(request.quantity, 3)

    def test_estimated_post_patch_and_get_keep_the_stock_contract(self):
        payload = stock_payload(expiry_type="estimated", expiry_precision="day", expires_on="2027-07-15")
        item = StockResponse.model_validate(payload)
        self.service.create.return_value = item
        response = self.request("POST", json=count_payload(
            expiry_type="estimated", expiry_precision="day", expires_on="2027-07-15",
        ))
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json(), payload)
        self.assertEqual(self.service.create.call_args.args[1].expiry_type, "estimated")

        updated = {**payload, "version": 2}
        item = StockResponse.model_validate(updated)
        self.service.patch.return_value = item
        response = self.request("PATCH", "/v1/stocks/101", json={"expected_version": 1, "expiry_type": "estimated"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), updated)
        self.assertEqual(self.service.patch.call_args.args[2].expiry_type, "estimated")

        self.service.list_stocks.return_value = [item]
        self.service.get_stock.return_value = item
        for path, expected in (("/v1/stocks", {"items": [updated]}), ("/v1/stocks/101", updated)):
            response = self.request("GET", path)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), expected)

    def test_invalid_expiry_type_returns_field_error_without_writing(self):
        for value in ("unknown", "Estimated", "", 123, True, []):
            for method, path, payload in (
                ("POST", "/v1/stocks", count_payload(expiry_type=value)),
                ("PATCH", "/v1/stocks/101", {"expected_version": 1, "expiry_type": value}),
            ):
                with self.subTest(method=method, value=value):
                    response = self.request(method, path, json=payload)
                    self.assertEqual(response.status_code, 422, response.text)
                    error = response.json()["error"]
                    self.assertEqual(error["code"], "VALIDATION_ERROR")
                    self.assertEqual(error["details"][0]["field"], "expiry_type")
        self.service.create.assert_not_called()
        self.service.patch.assert_not_called()

    def test_bulk_post_uses_the_same_route_and_null_response_fields(self):
        payload = stock_payload(**bulk_payload(), quantity=None, unit_code=None)
        self.service.create.return_value = StockResponse.model_validate(payload)
        response = self.request("POST", json=bulk_payload())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), payload)

    def test_null_expiry_is_preserved_by_post_patch_list_and_detail(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        for payload in (count_payload(quantity=0, **nulls), bulk_payload(remaining_level="empty", **nulls)):
            with self.subTest(quantity_type=payload["quantity_type"]):
                body = stock_payload(**payload, **({"quantity": None, "unit_code": None}
                                                   if payload["quantity_type"] == "bulk" else {}))
                item = StockResponse.model_validate(body)
                self.service.create.return_value = item
                response = self.request("POST", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                self.assertEqual(response.json(), body)
                request = self.service.create.call_args.args[1]
                self.assertTrue(all(field in request.model_fields_set for field in nulls))
                self.service.patch.return_value = item
                response = self.request("PATCH", "/v1/stocks/101", json={"expected_version": 1, **nulls})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), body)
                self.assertEqual(self.service.patch.call_args.args[2].model_dump(exclude_unset=True),
                                 {"expected_version": 1, **nulls})
                self.service.list_stocks.return_value = [item]
                self.service.get_stock.return_value = item
                for path, expected in (("/v1/stocks", {"items": [body]}), ("/v1/stocks/101", body)):
                    response = self.request("GET", path)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json(), expected)

    def test_invalid_expiry_combinations_return_common_422_before_service(self):
        for payload in (count_payload(expires_on=None, expiry_precision=None, expiry_type=None),
                        bulk_payload(expires_on=None, expiry_precision=None, expiry_type=None),
                        count_payload(quantity=0, expires_on=None)):
            response = self.request("POST", json=payload)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        for changes in ({"expires_on": None}, {"expiry_precision": None},
                        {"expires_on": None, "expiry_precision": None}):
            response = self.request("PATCH", "/v1/stocks/101", json={"expected_version": 1, **changes})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.service.create.assert_not_called()
        self.service.patch.assert_not_called()

    def test_list_contract_and_empty_list(self):
        response = self.request("GET")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})
        self.service.list_stocks.assert_called_once_with(self.a.household_id)

    def test_list_and_detail_receive_authenticated_household(self):
        item = StockResponse.model_validate(stock_payload())
        self.service.list_stocks.return_value = [item]
        self.service.get_stock.return_value = item
        self.assertEqual(self.request("GET", token="b").json(), {"items": [stock_payload()]})
        self.assertEqual(self.request("GET", "/v1/stocks/101", token="b").json(), stock_payload())
        self.service.list_stocks.assert_called_once_with(self.b.household_id)
        self.service.get_stock.assert_called_once_with(self.b.household_id, "101")

    def test_unknown_or_other_household_detail_is_404(self):
        response = self.request("GET", "/v1/stocks/999")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")

    def test_missing_token_is_401_for_each_route(self):
        for method, path in (("POST", "/v1/stocks"), ("GET", "/v1/stocks"), ("GET", "/v1/stocks/101")):
            with self.subTest(method=method, path=path):
                response = self.request(method, path, token=None, json=count_payload() if method == "POST" else None)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()["error"]["code"], "UNAUTHORIZED")
        self.service.create.assert_not_called()
        self.service.list_stocks.assert_not_called()
        self.service.get_stock.assert_not_called()

    def test_invalid_token_and_auth_outage_remain_distinct(self):
        for error, status, code in (
            (ValueError("invalid"), 401, "UNAUTHORIZED"),
            (firebase_auth.CertificateFetchError("unavailable", None), 503, "AUTH_SERVICE_UNAVAILABLE"),
        ):
            with self.subTest(code=code), mock.patch.object(auth, "verify_token", side_effect=error):
                response = self.request("GET")
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["error"]["code"], code)

    def test_uninitialized_account_is_not_created_by_stock_routes(self):
        for method, path in (("POST", "/v1/stocks"), ("GET", "/v1/stocks"), ("GET", "/v1/stocks/101")):
            response = self.request(method, path, token="new", json=count_payload() if method == "POST" else None)
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
        self.assertIsNone(self.accounts.find_by_uid("uid-new"))
        self.service.create.assert_not_called()

    def test_invalid_input_returns_common_422_without_saving(self):
        for changes in ({"quantity": -1}, {"name": " "}, {"expires_on": "2027-07-30"},
                        {"content_amount": 70.125, "content_unit": "g"}, {"household_id": "999"}):
            with self.subTest(changes=changes):
                response = self.request("POST", json=count_payload(**changes))
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
                self.assertIsInstance(response.json()["error"]["details"], list)
        self.service.create.assert_not_called()

    def test_field_validation_error_identifies_quantity(self):
        response = self.request("POST", json=count_payload(quantity="3"))
        self.assertEqual(response.json()["error"]["details"][0]["field"], "quantity")

    def test_malformed_id_is_422(self):
        response = self.request("GET", "/v1/stocks/invalid")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")

    def test_patch_returns_updated_stock_and_authenticated_household(self):
        updated = stock_payload(version=2, quantity=0)
        self.service.patch.return_value = StockResponse.model_validate(updated)
        response = self.request("PATCH", "/v1/stocks/101", token="b",
                                json={"expected_version": 1, "quantity": 0})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), updated)
        household_id, stock_id, request = self.service.patch.call_args.args
        self.assertEqual((household_id, stock_id), (self.b.household_id, "101"))
        self.assertEqual(request.model_dump(exclude_unset=True), {"expected_version": 1, "quantity": 0})

    def test_delete_returns_empty_204_without_expected_version(self):
        response = self.request("DELETE", "/v1/stocks/101", token="b")
        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(response.content, b"")
        self.service.delete.assert_called_once_with(self.b.household_id, "101")

    def test_mutations_require_auth_and_initialized_household(self):
        for method in ("PATCH", "DELETE"):
            for token, status, code in ((None, 401, "UNAUTHORIZED"),
                                        ("new", 404, "ACCOUNT_NOT_INITIALIZED")):
                with self.subTest(method=method, token=token):
                    response = self.request(method, "/v1/stocks/101", token=token,
                                            json={"expected_version": 1, "quantity": 2})
                    self.assertEqual(response.status_code, status, response.text)
                    self.assertEqual(response.json()["error"]["code"], code)
            for error, status, code in (
                (ValueError("invalid"), 401, "UNAUTHORIZED"),
                (firebase_auth.CertificateFetchError("unavailable", None), 503, "AUTH_SERVICE_UNAVAILABLE"),
            ):
                with self.subTest(method=method, code=code), mock.patch.object(auth, "verify_token", side_effect=error):
                    response = self.request(method, "/v1/stocks/101", json={"expected_version": 1})
                    self.assertEqual(response.status_code, status, response.text)
                    self.assertEqual(response.json()["error"]["code"], code)
        self.service.patch.assert_not_called()
        self.service.delete.assert_not_called()

    def test_mutation_service_errors_use_common_contract(self):
        for method, operation in (("PATCH", self.service.patch), ("DELETE", self.service.delete)):
            errors = [(404, "RESOURCE_NOT_FOUND")]
            if method == "PATCH":
                errors.append((409, "STOCK_CONFLICT"))
            for status, code in errors:
                operation.side_effect = ApiException(status, code, "再確認してください")
                response = self.request(method, "/v1/stocks/101", json={"expected_version": 1})
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.json()["error"]["code"], code)
                self.assertEqual(response.json()["error"]["details"], [])

    def test_patch_rejects_invalid_scalar_fields_without_writing(self):
        for changes in ({}, {"expected_version": None}, {"expected_version": True},
                        {"expected_version": 0}, {"expected_version": "1"},
                        {"expected_version": 1, "quantity": -1}, {"expected_version": 1, "quantity": 1000},
                        {"expected_version": 1, "quantity": None}, {"expected_version": 1, "name": " "},
                        {"expected_version": 1, "content_amount": 70.125, "content_unit": "g"},
                        {"expected_version": 1, "expires_on": "2027-07-30", "expiry_precision": "month"},
                        {"expected_version": 1, "household_id": "99"},
                        {"expected_version": 1, "input_method": "manual"}):
            with self.subTest(changes=changes):
                response = self.request("PATCH", "/v1/stocks/101", json=changes)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.service.patch.assert_not_called()

    def test_mutation_malformed_ids_keep_existing_422_contract(self):
        for method in ("PATCH", "DELETE"):
            response = self.request(method, "/v1/stocks/abc", json={"expected_version": 1})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.service.patch.assert_not_called()
        self.service.delete.assert_not_called()

    def test_unexpected_db_error_does_not_leak_internal_details(self):
        self.service.list_stocks.side_effect = OperationalError("SELECT secret", {}, Exception("private endpoint"))
        response = self.request("GET")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
        self.assertNotIn("SELECT", response.text)
        self.assertNotIn("private endpoint", response.text)


if __name__ == "__main__":
    unittest.main()
