"""POST /v1/recipes/{id}/complete を、本物の DB(PostgreSQL)で確かめる(#135・API設計 §7-6)。

Firebase の確認だけ差しかえる。TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
在庫は POST /v1/stocks で作り、提案(meal_plans・meal_plan_items・meal_plan_stock_uses)は DB に直接入れる
(提案を保存して割り当てを書く所は、まだこの API の外にあるため)。
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import auth
from core.errors import register_error_handlers
from tests.test_stock_create import bulk_payload, count_payload

with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused"}):
    from routers import recipe_completion, stocks

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def make_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(stocks.router)
    app.include_router(recipe_completion.router)
    return app


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class CookCompletionDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine
        from sqlalchemy.engine import make_url

        cls.engine = create_engine(make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg"))
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(config, "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from models import Recipe
        from services.account_repository import SqlAccountRepository

        self.uids = {token: "cook-test-" + uuid4().hex for token in ("a", "b", "new")}
        with Session(self.engine) as db:
            repo = SqlAccountRepository(db)
            self.a, _ = repo.create_if_absent(self.uids["a"], None)
            self.b, _ = repo.create_if_absent(self.uids["b"], None)
        with Session(self.engine, expire_on_commit=False) as db:
            suffix = uuid4().hex
            self.recipe, self.other_recipe = [Recipe(
                code=f"cook_{suffix}_{n}", name="作ったテスト料理", servings=2, cook_minutes=0,
                steps=["開ける"], cooking_method="非加熱", uses_fire=False, uses_cooking_water=False,
                cooking_water_ml=0, has_staple=True, has_protein=False, has_vegetable=False,
            ) for n in range(2)]
            db.add_all([self.recipe, self.other_recipe])
            db.commit()

        def get_test_db():
            with Session(self.engine) as db:
                yield db

        app = make_app()
        app.dependency_overrides[stocks.get_db] = get_test_db
        app.dependency_overrides[recipe_completion.get_db] = get_test_db
        self.client = TestClient(app, raise_server_exceptions=False)
        patcher = mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": self.uids[token]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import Household, Recipe

        with Session(self.engine) as db:
            # 家庭を消すと、在庫・提案・「作った」の記録もいっしょに消える(CASCADE)
            db.execute(delete(Household).where(Household.id.in_([self.a.household_id, self.b.household_id])))
            db.execute(delete(Recipe).where(Recipe.id.in_([self.recipe.id, self.other_recipe.id])))
            db.commit()
        self.client.close()

    # ---- 手伝い ----

    def request(self, method, path, token="a", **kwargs):
        return self.client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)

    def add_stock(self, token="a", **changes) -> dict:
        payload = bulk_payload(**changes) if changes.pop("bulk", False) else count_payload(**changes)
        response = self.request("POST", "/v1/stocks", token=token, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def add_suggestion(self, uses, household_id=None, recipe_id=None, expires_at=None) -> str:
        """提案を1つ保存する。uses は (在庫, 使う個数) のならび。個数 None は「計算できない」"""
        from sqlalchemy.orm import Session

        from models import MealPlan, MealPlanItem, MealPlanStockUse

        with Session(self.engine) as db:
            plan = MealPlan(
                household_id=household_id or self.a.household_id, kind="today", mode="normal", status="success",
                expires_at=expires_at,
                items=[MealPlanItem(recipe_id=recipe_id or self.recipe.id, rank=1, servings=Decimal("2.0"))],
            )
            db.add(plan)
            db.flush()
            for stock, quantity in uses:
                db.add(MealPlanStockUse(
                    meal_plan_item_id=plan.items[0].id, stock_item_id=int(stock["id"]),
                    stock_version=stock["version"], quantity=quantity,
                    calculation_status="unknown" if quantity is None and stock["quantity_type"] == "count" else "verified",
                    stock_name=stock["name"], expires_on=stock["expires_on"],
                    expiry_precision=stock["expiry_precision"], unit_id=self.unit_id(stock["unit_code"]),
                ))
            db.commit()
            return str(plan.items[0].id)

    def unit_id(self, code):
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from models import Unit

        if code is None:
            return None
        with Session(self.engine) as db:
            return db.scalar(select(Unit.id).where(Unit.code == code))

    def complete(self, suggestion_id, versions, bulk=(), key=None, recipe_id=None, token="a"):
        body = {
            "suggestion_id": suggestion_id,
            "idempotency_key": key or "cook-" + uuid4().hex,
            "expected_stock_versions": [{"stock_id": s["id"], "version": s["version"]} for s in versions],
            "bulk_remaining_updates": [{"stock_id": s["id"], "remaining_level": level} for s, level in bulk],
        }
        path = f"/v1/recipes/{recipe_id or self.recipe.id}/complete"
        return self.request("POST", path, token=token, json=body), body

    def get_stock(self, stock, token="a") -> dict:
        return self.request("GET", "/v1/stocks/" + stock["id"], token=token).json()

    def cook_log_count(self) -> int:
        from sqlalchemy import func, select
        from sqlalchemy.orm import Session

        from models import CookLog

        with Session(self.engine) as db:
            return db.scalar(select(func.count()).select_from(CookLog).where(
                CookLog.household_id == self.a.household_id))

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.json()["error"]["code"], code)

    # ---- うまくいくとき ----

    def test_deducts_count_stock_and_updates_bulk_level(self):
        tuna = self.add_stock(quantity=3)
        pasta = self.add_stock(bulk=True)
        suggestion = self.add_suggestion([(tuna, 2), (pasta, None)])

        response, _ = self.complete(suggestion, [tuna, pasta], bulk=[(pasta, "half")])

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["suggestion_id"], suggestion)
        self.assertTrue(result["completion_id"].isdecimal())
        self.assertEqual(result["shortages"], [])
        self.assertCountEqual(result["updated_stocks"], [
            {"stock_id": tuna["id"], "version": 2, "quantity": 1, "unit_code": "can"},
            {"stock_id": pasta["id"], "version": 2, "remaining_level": "half"},
        ])
        self.assertEqual(self.get_stock(tuna), {**tuna, "quantity": 1, "version": 2})
        self.assertEqual(self.get_stock(pasta), {**pasta, "remaining_level": "half", "version": 2})

    def test_saves_cook_log_with_values_at_that_time(self):
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from models import CookLog

        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 2)])
        response, body = self.complete(suggestion, [tuna])
        self.assertEqual(response.status_code, 200, response.text)
        with Session(self.engine) as db:
            log = db.scalar(select(CookLog).where(CookLog.id == int(response.json()["completion_id"])))
            self.assertEqual((log.household_id, log.recipe_id, log.suggestion_id, log.meal_plan_item_id),
                             (self.a.household_id, self.recipe.id, int(suggestion), int(suggestion)))
            self.assertEqual((log.servings, log.idempotency_key, len(log.request_hash)),
                             (Decimal("2.0"), body["idempotency_key"], 64))
            [item] = log.items
            self.assertEqual(
                (item.stock_item_id, item.requested_quantity, item.deducted_quantity, item.shortage_quantity,
                 item.quantity_after, item.version_after, item.reason_code),
                (int(tuna["id"]), 2, 2, 0, 1, 2, None),
            )

    def test_updated_stocks_come_in_expiry_order(self):
        later = self.add_stock(quantity=2, expires_on="2028-01-31")
        bulk_latest = self.add_stock(bulk=True, expires_on="2029-12-31")
        sooner = self.add_stock(quantity=2, expires_on="2027-01-31")
        suggestion = self.add_suggestion([(later, 1), (bulk_latest, None), (sooner, 1)])
        response, _ = self.complete(suggestion, [later, bulk_latest, sooner], bulk=[(bulk_latest, "low")])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([s["stock_id"] for s in response.json()["updated_stocks"]],
                         [sooner["id"], later["id"], bulk_latest["id"]])

    def test_shortage_deducts_to_zero_and_reports_missing_amount(self):
        tuna = self.add_stock(quantity=2)
        suggestion = self.add_suggestion([(tuna, 3)])
        response, _ = self.complete(suggestion, [tuna])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["updated_stocks"],
                         [{"stock_id": tuna["id"], "version": 2, "quantity": 0, "unit_code": "can"}])
        self.assertEqual(response.json()["shortages"], [{
            "stock_id": tuna["id"], "requested_quantity": 3, "actually_deducted_quantity": 2,
            "shortage_quantity": 1, "unit_code": "can", "reason_code": "INSUFFICIENT_STOCK",
        }])
        self.assertEqual(self.get_stock(tuna)["quantity"], 0)  # マイナスにしない

    def test_same_stock_used_by_two_ingredients_is_added_up(self):
        tuna = self.add_stock(quantity=5)
        suggestion = self.add_suggestion([(tuna, 1), (tuna, 2)])
        response, _ = self.complete(suggestion, [tuna])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.get_stock(tuna)["quantity"], 2)
        self.assertEqual(len(response.json()["updated_stocks"]), 1)

    def test_unknown_amount_is_not_deducted_and_not_reported_as_zero(self):
        tuna = self.add_stock(quantity=3)
        mackerel = self.add_stock(quantity=3, name="さば缶")
        suggestion = self.add_suggestion([(tuna, None), (mackerel, 1)])
        response, _ = self.complete(suggestion, [mackerel])  # 計算できない在庫は更新しないので version を送らない
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["shortages"], [{
            "stock_id": tuna["id"], "requested_quantity": None, "actually_deducted_quantity": None,
            "shortage_quantity": None, "unit_code": "can", "reason_code": "CALCULATION_UNKNOWN",
        }])
        self.assertEqual([s["stock_id"] for s in response.json()["updated_stocks"]], [mackerel["id"]])
        self.assertEqual(self.get_stock(tuna), tuna)

    def test_suggestion_without_stock_uses_is_recorded(self):
        suggestion = self.add_suggestion([])
        response, _ = self.complete(suggestion, [])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()["updated_stocks"], response.json()["shortages"]), ([], []))
        self.assertEqual(self.cook_log_count(), 1)

    # ---- 二重に減らさない ----

    def test_same_key_and_same_body_returns_first_result_without_deducting_again(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)])
        first, body = self.complete(suggestion, [tuna])
        self.assertEqual(first.status_code, 200, first.text)
        again = self.request("POST", f"/v1/recipes/{self.recipe.id}/complete", json=body)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json(), first.json())
        self.assertEqual(self.get_stock(tuna)["quantity"], 2)  # 1回だけ減った
        self.assertEqual(self.cook_log_count(), 1)

    def test_replay_does_not_look_at_current_stock_or_suggestion(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import MealPlan

        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)])
        first, body = self.complete(suggestion, [tuna])
        self.assertEqual(first.status_code, 200, first.text)
        # 在庫を消し、提案も消しても、同じキーの再送は1回目と同じ返事(DB設計 4-17)
        self.assertEqual(self.request("DELETE", "/v1/stocks/" + tuna["id"]).status_code, 204)
        with Session(self.engine) as db:
            db.execute(delete(MealPlan).where(MealPlan.household_id == self.a.household_id))
            db.commit()
        again = self.request("POST", f"/v1/recipes/{self.recipe.id}/complete", json=body)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json(), first.json())

    def test_same_key_with_reordered_lists_is_the_same_request(self):
        tuna = self.add_stock(quantity=3)
        mackerel = self.add_stock(quantity=3, name="さば缶")
        suggestion = self.add_suggestion([(tuna, 1), (mackerel, 1)])
        first, body = self.complete(suggestion, [tuna, mackerel])
        self.assertEqual(first.status_code, 200, first.text)
        body["expected_stock_versions"].reverse()
        again = self.request("POST", f"/v1/recipes/{self.recipe.id}/complete", json=body)
        self.assertEqual(again.json(), first.json())

    def test_same_key_with_different_body_is_409(self):
        tuna = self.add_stock(quantity=3)
        pasta = self.add_stock(bulk=True)
        suggestion = self.add_suggestion([(tuna, 1), (pasta, None)])
        first, body = self.complete(suggestion, [tuna, pasta], bulk=[(pasta, "half")])
        self.assertEqual(first.status_code, 200, first.text)
        changed = {**body, "bulk_remaining_updates": [{"stock_id": pasta["id"], "remaining_level": "low"}]}
        self.assert_error(self.request("POST", f"/v1/recipes/{self.recipe.id}/complete", json=changed),
                          409, "IDEMPOTENCY_CONFLICT")
        other_recipe = self.request("POST", f"/v1/recipes/{self.other_recipe.id}/complete", json=body)
        self.assert_error(other_recipe, 409, "IDEMPOTENCY_CONFLICT")
        self.assertEqual(self.get_stock(pasta)["remaining_level"], "half")

    def test_keys_are_per_household(self):
        tuna_a = self.add_stock(quantity=3)
        tuna_b = self.add_stock(token="b", quantity=3)
        suggestion_a = self.add_suggestion([(tuna_a, 1)])
        suggestion_b = self.add_suggestion([(tuna_b, 1)], household_id=self.b.household_id)
        first, _ = self.complete(suggestion_a, [tuna_a], key="cook-shared")
        second, _ = self.complete(suggestion_b, [tuna_b], key="cook-shared", token="b")
        self.assertEqual((first.status_code, second.status_code), (200, 200), second.text)
        self.assertNotEqual(first.json()["completion_id"], second.json()["completion_id"])

    def test_cooking_same_suggestion_with_new_key_is_not_allowed(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)])
        first, _ = self.complete(suggestion, [tuna])
        self.assertEqual(first.status_code, 200, first.text)
        # 同じ1食の再調理は禁止。更新後versionを送っても新しい提案が必要。
        again, _ = self.complete(suggestion, [{**tuna, "version": 2}])
        self.assert_error(again, 409, "SUGGESTION_ALREADY_COOKED")
        self.assertEqual(self.get_stock(tuna)["quantity"], 2)

    def test_simultaneous_requests_deduct_only_once(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)])
        same_key = {"suggestion_id": suggestion, "idempotency_key": "cook-same",
                    "expected_stock_versions": [{"stock_id": tuna["id"], "version": 1}]}
        other_key = {**same_key, "idempotency_key": "cook-other"}
        path = f"/v1/recipes/{self.recipe.id}/complete"
        with ThreadPoolExecutor(max_workers=3) as pool:
            responses = list(pool.map(lambda b: self.request("POST", path, json=b), [same_key, same_key, other_key]))
        ok = [r for r in responses if r.status_code == 200]
        self.assertTrue(all(r.status_code in (200, 409) for r in responses), [r.text for r in responses])
        self.assertEqual(len({r.json()["completion_id"] for r in ok}), 1)
        self.assertEqual(self.get_stock(tuna)["quantity"], 2)
        self.assertEqual(self.cook_log_count(), 1)

    def test_simultaneous_resends_with_same_key_all_get_first_result(self):
        path = f"/v1/recipes/{self.recipe.id}/complete"
        for round_ in range(5):
            with self.subTest(round=round_):
                tuna = self.add_stock(quantity=9)
                suggestion = self.add_suggestion([(tuna, 1)])
                body = {"suggestion_id": suggestion, "idempotency_key": f"cook-resend-{round_}",
                        "expected_stock_versions": [{"stock_id": tuna["id"], "version": 1}]}
                with ThreadPoolExecutor(max_workers=4) as pool:
                    responses = list(pool.map(lambda b: self.request("POST", path, json=b), [body] * 4))
                self.assertEqual([r.status_code for r in responses], [200] * 4, [r.text for r in responses])
                self.assertEqual(len({r.text for r in responses}), 1)
                self.assertEqual(self.get_stock(tuna)["quantity"], 8)

    def test_simultaneous_resends_without_stock_uses_get_first_result(self):
        # ロックする在庫がないときは、UNIQUE(household_id, idempotency_key) で止めて1回目の結果を返す
        suggestion = self.add_suggestion([])
        body = {"suggestion_id": suggestion, "idempotency_key": "cook-empty", "expected_stock_versions": []}
        path = f"/v1/recipes/{self.recipe.id}/complete"
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda b: self.request("POST", path, json=b), [body] * 4))
        self.assertEqual([r.status_code for r in responses], [200] * 4, [r.text for r in responses])
        self.assertEqual(len({r.text for r in responses}), 1)
        self.assertEqual(self.cook_log_count(), 1)

    def test_unique_key_violation_returns_first_result(self):
        # 1回目の確認のあと、保存するまでのあいだに同じキーが保存された場合(UNIQUE 違反)を作る
        from sqlalchemy.orm import Session

        from schemas.cook_completion import CookCompleteRequest
        from services.cook_completion_service import CookCompletionService

        suggestion = self.add_suggestion([])
        first, body = self.complete(suggestion, [])
        self.assertEqual(first.status_code, 200, first.text)
        with Session(self.engine) as db:
            service = CookCompletionService(db)
            real_replay = service._replay
            calls = []

            def replay_missing_first_time(*args):
                calls.append(args)
                return None if len(calls) == 1 else real_replay(*args)

            with mock.patch.object(service, "_replay", side_effect=replay_missing_first_time):
                result = service.complete(self.a.household_id, self.recipe.id,
                                          CookCompleteRequest.model_validate(body))
        self.assertEqual(result.model_dump(mode="json"), first.json())
        self.assertEqual(self.cook_log_count(), 1)

    def test_same_stock_with_two_different_snapshot_versions_is_409(self):
        tuna = self.add_stock(quantity=5)
        suggestion = self.add_suggestion([(tuna, 1), ({**tuna, "version": 2}, 1)])
        response, _ = self.complete(suggestion, [tuna])
        self.assert_error(response, 409, "STOCK_CONFLICT")

    # ---- 在庫が変わっていたとき(楽観ロック) ----

    def test_stock_changed_after_suggestion_is_409_and_nothing_changes(self):
        tuna = self.add_stock(quantity=3)
        mackerel = self.add_stock(quantity=3, name="さば缶")
        suggestion = self.add_suggestion([(tuna, 1), (mackerel, 1)])
        patched = self.request("PATCH", "/v1/stocks/" + mackerel["id"], json={"expected_version": 1, "quantity": 5})
        self.assertEqual(patched.status_code, 200, patched.text)

        response, _ = self.complete(suggestion, [tuna, patched.json()])

        self.assert_error(response, 409, "STOCK_CONFLICT")
        self.assertEqual(self.get_stock(tuna), tuna)  # 途中だけ減った状態を作らない
        self.assertEqual(self.cook_log_count(), 0)

    def test_wrong_expected_version_is_409(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)])
        response, _ = self.complete(suggestion, [{**tuna, "version": 9}])
        self.assert_error(response, 409, "STOCK_CONFLICT")
        self.assertEqual(self.get_stock(tuna), tuna)

    def test_stock_deleted_after_suggestion_is_409(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)])
        self.assertEqual(self.request("DELETE", "/v1/stocks/" + tuna["id"]).status_code, 204)
        response, _ = self.complete(suggestion, [tuna])
        self.assert_error(response, 409, "STOCK_CONFLICT")
        self.assertEqual(self.cook_log_count(), 0)

    def test_expired_suggestion_is_409(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)], expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        response, _ = self.complete(suggestion, [tuna])
        self.assert_error(response, 409, "SUGGESTION_EXPIRED")
        self.assertEqual(self.get_stock(tuna), tuna)

    def test_not_yet_expired_suggestion_can_be_completed(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)], expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        response, _ = self.complete(suggestion, [tuna])
        self.assertEqual(response.status_code, 200, response.text)

    # ---- 本文の矛盾(422) ----

    def test_versions_must_cover_exactly_the_updated_stocks(self):
        tuna = self.add_stock(quantity=3)
        pasta = self.add_stock(bulk=True)
        unrelated = self.add_stock(quantity=3, name="関係ない缶")
        suggestion = self.add_suggestion([(tuna, 1), (pasta, None)])
        cases = {
            "version が足りない": ([tuna], [(pasta, "half")]),
            "関係ない在庫": ([tuna, pasta, unrelated], [(pasta, "half")]),
            "大袋の残量がない": ([tuna, pasta], []),
            "数の在庫に残量": ([tuna, pasta], [(pasta, "half"), (tuna, "low")]),
        }
        for name, (versions, bulk) in cases.items():
            with self.subTest(name):
                response, _ = self.complete(suggestion, versions, bulk=bulk)
                self.assert_error(response, 422, "VALIDATION_ERROR")
        self.assertEqual(self.get_stock(tuna), tuna)
        self.assertEqual(self.get_stock(pasta), pasta)
        self.assertEqual(self.cook_log_count(), 0)

    def test_unknown_amount_stock_must_not_be_sent_as_updated(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, None)])
        response, _ = self.complete(suggestion, [tuna])
        self.assert_error(response, 422, "VALIDATION_ERROR")

    def test_invalid_body_uses_common_error_shape(self):
        response = self.request("POST", f"/v1/recipes/{self.recipe.id}/complete",
                                json={"suggestion_id": 1, "idempotency_key": "k", "expected_stock_versions": []})
        self.assert_error(response, 422, "VALIDATION_ERROR")
        self.assertIn("suggestion_id", [d["field"] for d in response.json()["error"]["details"]])

    # ---- 家庭・レシピ・ログイン ----

    def test_other_households_suggestion_is_404(self):
        tuna_b = self.add_stock(token="b", quantity=3)
        suggestion_b = self.add_suggestion([(tuna_b, 1)], household_id=self.b.household_id)
        response, _ = self.complete(suggestion_b, [tuna_b])
        self.assert_error(response, 404, "RESOURCE_NOT_FOUND")
        self.assertEqual(self.get_stock(tuna_b, token="b"), tuna_b)

    def test_suggestion_with_other_households_stock_is_409(self):
        # 万一、割り当てに他の家庭の在庫が入っていても、減らさない
        tuna_b = self.add_stock(token="b", quantity=3)
        suggestion = self.add_suggestion([(tuna_b, 1)])
        response, _ = self.complete(suggestion, [tuna_b])
        self.assert_error(response, 409, "STOCK_CONFLICT")
        self.assertEqual(self.get_stock(tuna_b, token="b"), tuna_b)

    def test_wrong_recipe_or_unknown_ids_are_404(self):
        tuna = self.add_stock(quantity=3)
        suggestion = self.add_suggestion([(tuna, 1)])
        cases = {
            "ちがうレシピ": (suggestion, self.other_recipe.id),
            "ない提案": ("9223372036854775807", self.recipe.id),
            "大きすぎるレシピID": (suggestion, "9" * 30),
            "0のレシピID": (suggestion, "0"),
        }
        for name, (sid, rid) in cases.items():
            with self.subTest(name):
                response, _ = self.complete(sid, [tuna], recipe_id=rid)
                self.assert_error(response, 404, "RESOURCE_NOT_FOUND")
        self.assertEqual(self.get_stock(tuna), tuna)

    def test_login_and_account_are_required(self):
        response = self.client.post(f"/v1/recipes/{self.recipe.id}/complete", json={})
        self.assert_error(response, 401, "UNAUTHORIZED")
        response, _ = self.complete("1", [], token="new")
        self.assert_error(response, 404, "ACCOUNT_NOT_INITIALIZED")
