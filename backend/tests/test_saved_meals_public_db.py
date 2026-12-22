"""Public saved-meal GETs on disposable PostgreSQL
no real Firebase or AI."""

from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, null, select, text, update
from sqlalchemy.orm import Session

from core import auth
from models import FamilyMember, Household, MealPlan, MealPlanItem, MealPlanStockUse, Recipe, StockItem, SuggestionUse
from services.meal_proposal_public import MealProposalPublicReadService
from tests import test_meal_suggestions_db as fixture


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class SavedMealPublicDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixture.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.TodayPublicDatabaseTests.tearDownClass.__func__)
    selection = fixture.TodayPublicDatabaseTests.selection
    stock_for = fixture.TodayPublicDatabaseTests.stock_for
    water_stock = fixture.TodayPublicDatabaseTests.water_stock
    public = fixture.TodayPublicDatabaseTests.public
    generate_internal = fixture.TodayPublicDatabaseTests.generate_internal

    async def asyncTearDown(self):
        try:
            await fixture.TodayPublicDatabaseTests.asyncTearDown(self)
        finally:
            self.db.close()

    async def asyncSetUp(self):
        await fixture.TodayPublicDatabaseTests.asyncSetUp(self)
        from main import app
        from routers import meal_suggestions, recipe_detail

        def detail_session():
            with Session(self.engine) as db:
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                yield db

        self.client = TestClient(app, raise_server_exceptions=True)
        self.addCleanup(self.client.close)
        patcher = mock.patch.dict(
            app.dependency_overrides,
            {
                recipe_detail.get_recipe_detail_db: detail_session,
                meal_suggestions.get_saved_meal_service: lambda: MealProposalPublicReadService(
                    session_factory=lambda: Session(self.engine, expire_on_commit=False)
                ),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(auth, "verify_token", return_value={"uid": self.uid})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.headers = {"Authorization": "Bearer synthetic-public-get"}

    def get(self, path="/v1/meal-suggestions"):
        return self.client.get(path, headers=self.headers)

    async def test_today_matches_saved_snapshot_and_detail_without_usage_or_stock_changes(self):
        self.stock_for("R019")
        self.selections *= 3
        generated = (await self.public()).suggestions[0]
        with Session(self.engine) as db:
            before = [
                (s.id, s.quantity, s.version)
                for s in db.scalars(
                    select(StockItem).where(StockItem.household_id == self.household_id).order_by(StockItem.id)
                )
            ]
            used = db.scalar(
                select(func.count()).select_from(SuggestionUse).where(SuggestionUse.household_id == self.household_id)
            )
        with (
            mock.patch.dict(os.environ, {"MEAL_AGENT_ENABLED": "0"}),
            mock.patch("services.meal_agent.MealAgentService.generate", side_effect=AssertionError("AI forbidden")),
            mock.patch("services.usage_service.reserve", side_effect=AssertionError("quota forbidden")),
        ):
            response = self.get()
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), self.get().json())
        body = response.json()
        item = body["proposal"]["suggestions"][0]
        self.assertEqual(body["status"], "saved")
        self.assertEqual([m["rank"] for m in body["proposal"]["suggestions"]], [1, 2, 3])
        self.assertEqual(item["suggestion_id"], generated.suggestion_id)
        self.assertEqual(item["age_group_counts"], generated.age_group_counts.model_dump())
        self.assertEqual(item["stock_uses"], [u.model_dump(mode="json") for u in generated.stock_uses])
        self.assertEqual(item["additional_ingredients"], [u.model_dump() for u in generated.additional_ingredients])
        self.assertFalse(item["is_cooked"])
        self.assertIsNone(item["cooked_at"])
        self.assertEqual(item["cooking_water_ml"], 0)
        self.assertNotIn("water", body["proposal"])
        self.assertNotIn("member_count", body["proposal"])
        self.assertNotIn("baby_stocks", body["proposal"])
        with Session(self.engine) as db:
            after = [
                (s.id, s.quantity, s.version)
                for s in db.scalars(
                    select(StockItem).where(StockItem.household_id == self.household_id).order_by(StockItem.id)
                )
            ]
            self.assertEqual(before, after)
            self.assertEqual(
                used,
                db.scalar(
                    select(func.count())
                    .select_from(SuggestionUse)
                    .where(SuggestionUse.household_id == self.household_id)
                ),
            )

    async def test_each_mode_retains_nine_meals_partial_and_saved_not_found(self):
        self.stock_for("R005", quantity=40)
        for mode in ("normal", "no_fire", "no_cooking_water"):
            self.selections = [
                self.selection("R005", day=d, meal=m) for d in (1, 2, 3) for m in ("breakfast", "lunch", "dinner")
            ]
            await self.generate_internal(kind="three_days", mode=mode)
            r = self.get("/v1/meal-plans?mode=" + mode)
            self.assertEqual(r.status_code, 200, r.text)
            p = r.json()["proposal"]
            self.assertEqual(p["mode"], mode)
            self.assertEqual((p["status"], p["requested_meals"], p["planned_meals"]), ("success", 9, 9))
            self.assertEqual(len(p["meals"]), 9)
            self.assertEqual(p["cooking_water_ml"], 0)
        self.selections = [self.selection("R005", day=2, meal="dinner")]
        await self.generate_internal(kind="three_days", mode="no_fire")
        p = self.get("/v1/meal-plans?mode=no_fire").json()["proposal"]
        self.assertEqual((p["status"], len(p["meals"]), len(p["unfilled_slots"])), ("partial", 1, 8))
        self.selections = []
        await self.generate_internal(kind="three_days", mode="no_fire")
        p = self.get("/v1/meal-plans?mode=no_fire").json()["proposal"]
        self.assertEqual((p["status"], p["meals"], len(p["unfilled_slots"])), ("not_found", [], 9))
        await self.public()
        today = self.get().json()
        self.assertEqual(today["status"], "saved")
        self.assertEqual((today["proposal"]["status"], today["proposal"]["suggestions"]), ("not_found", []))

    async def test_no_family_no_plan_is_not_created_but_uninitialized_account_is_404(self):
        self.db.delete(self.adult)
        self.db.commit()
        for path in ("/v1/meal-suggestions", "/v1/meal-plans"):
            r = self.get(path)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json(), {"status": "not_created", "proposal": None})
        with mock.patch.object(auth, "verify_token", return_value={"uid": self.uid + "-not-initialized"}):
            self.assertEqual(self.get().status_code, 404)

    async def test_latest_expired_is_409_and_never_falls_back_or_exposes_data(self):
        self.stock_for("R019")
        await self.public()
        with Session(self.engine) as db:
            db.execute(
                update(MealPlan)
                .where(MealPlan.household_id == self.household_id)
                .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
            db.commit()
        r = self.get()
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (409, "SUGGESTION_EXPIRED"))
        self.assertNotIn("proposal", r.json())

    async def test_v1_null_deleted_stocks_and_changed_family_are_not_fabricated(self):
        self.stock_for("R019")
        sid = (await self.public()).suggestions[0].suggestion_id
        with Session(self.engine) as db:
            row = db.get(MealPlanItem, int(sid))
            v1 = {k: v for k, v in row.calculation_snapshot.items() if k not in ("age_group_counts", "alternatives")}
            v1["schema_version"] = 1
            row.calculation_snapshot = v1
            db.execute(update(FamilyMember).where(FamilyMember.id == self.adult.id).values(age_group="elementary"))
            db.execute(delete(StockItem).where(StockItem.household_id == self.household_id))
            db.commit()
        r = self.get()
        self.assertEqual(r.status_code, 200, r.text)
        item = r.json()["proposal"]["suggestions"][0]
        self.assertIsNone(item["age_group_counts"])
        self.assertTrue(all(u["stock_id"] is None for u in item["stock_uses"]))
        self.assertTrue(all(u["quantity"] > 0 for u in item["stock_uses"]))
        with Session(self.engine) as db:
            self.assertEqual(db.get(MealPlanItem, int(sid)).calculation_snapshot, v1)
            db.execute(update(MealPlanItem).where(MealPlanItem.id == int(sid)).values(calculation_snapshot=null()))
            db.commit()
        item = self.get().json()["proposal"]["suggestions"][0]
        for key in ("age_group_counts", "member_ids", "additional_ingredients", "shortages", "cooking_water_ml"):
            self.assertIsNone(item[key], key)

    async def test_household_and_corrupt_foreign_stock_references_are_not_exposed(self):
        from services.account_repository import SqlAccountRepository

        self.stock_for("R019")
        await self.public()
        with Session(self.engine) as db:
            other, _ = SqlAccountRepository(db).create_if_absent(self.uid + "-other", None)
        try:
            with mock.patch.object(auth, "verify_token", return_value={"uid": self.uid + "-other"}):
                self.assertEqual(self.get().json(), {"status": "not_created", "proposal": None})
            with Session(self.engine) as db:
                stock = db.scalar(select(StockItem).where(StockItem.household_id == self.household_id))
                stock.household_id = other.household_id
                db.commit()
            r = self.get()
            self.assertEqual(r.status_code, 500)
            self.assertNotIn("統合テスト在庫", r.text)
        finally:
            with Session(self.engine) as db:
                db.execute(delete(Household).where(Household.id == other.household_id))
                db.commit()

    async def test_get_then_detail_then_reverse_cooking_preserves_expected_versions(self):
        from schemas.cook_completion import CookCompleteRequest
        from services.cook_completion_service import CookCompletionService

        self.stock_for("R019")
        self.selections = [self.selection("R019", day=1, meal=m) for m in ("breakfast", "lunch")]
        await self.generate_internal(kind="three_days")
        before = self.get("/v1/meal-plans").json()["proposal"]
        selected = before["meals"][1]
        detail = self.client.get(
            "/v1/recipes/" + selected["recipe_id"],
            params={"suggestion_id": selected["suggestion_id"]},
            headers=self.headers,
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["suggestion"]["stock_uses"], selected["stock_uses"])
        self.assertEqual(detail.json()["suggestion"]["age_group_counts"], selected["age_group_counts"])
        request = CookCompleteRequest(
            suggestion_id=selected["suggestion_id"],
            idempotency_key="get-reverse-lunch",
            expected_stock_versions=[
                {"stock_id": u["stock_id"], "version": u["stock_version"]} for u in selected["stock_uses"]
            ],
        )
        with Session(self.engine) as db:
            result = CookCompletionService(db).complete(self.household_id, int(selected["recipe_id"]), request)
        after = self.get("/v1/meal-plans").json()["proposal"]
        pending = after["meals"][0]
        self.assertEqual([m["is_cooked"] for m in after["meals"]], [False, True])
        self.assertTrue(all(u["stock_version"] == 2 for u in pending["stock_uses"]))
        with Session(self.engine) as db:
            self.assertTrue(
                all(
                    u.stock_version == 1
                    for u in db.scalars(
                        select(MealPlanStockUse).where(
                            MealPlanStockUse.meal_plan_item_id == int(pending["suggestion_id"])
                        )
                    )
                )
            )
            self.assertEqual(
                CookCompletionService(db).complete(self.household_id, int(selected["recipe_id"]), request), result
            )

    async def test_unknown_stock_quantity_and_shortage_stay_null(self):
        self.stock_for("R019")
        stock = self.db.scalar(select(StockItem).where(StockItem.household_id == self.household_id))
        stock.quantity_type = "bulk"
        stock.quantity = None
        stock.unit_id = None
        stock.remaining_level = "full"
        self.db.commit()
        await self.public()
        r = self.get()
        self.assertEqual(r.status_code, 200, r.text)
        item = r.json()["proposal"]["suggestions"][0]
        self.assertTrue(any(u["quantity"] is None and u["calculation_status"] == "unknown" for u in item["stock_uses"]))
        self.assertTrue(any(s["missing_quantity"] is None for s in item["shortages"]))
        self.assertEqual(
            item["additional_ingredients"], self.get().json()["proposal"]["suggestions"][0]["additional_ingredients"]
        )

    async def test_saved_alternative_keeps_only_disliked_children_and_proposal_time_counts(self):
        from models import MemberDislike

        children = [
            FamilyMember(household_id=self.household_id, age_group=age, sort_order=i)
            for i, age in enumerate(("elementary", "elementary", "preschool", "infant"), 2)
        ]
        self.db.add_all(children)
        self.db.flush()
        self.db.add_all(
            [MemberDislike(family_member_id=m.id, kind="flavor", name="カレー", tag_code="curry") for m in children[:3]]
        )
        self.db.commit()
        self.stock_for("R003", "R013")
        aid = str(self.recipe_ids["R013"])
        self.selections = [self.selection("R003", alternatives=[{"recipe_id": aid}, {"recipe_id": aid}])]
        generated = (await self.public()).suggestions[0]
        item = self.get().json()["proposal"]["suggestions"][0]
        self.assertEqual(item["age_group_counts"], {"adult": 1, "elementary": 0, "preschool": 0})
        self.assertEqual(item["member_ids"], [str(self.adult.id)])
        self.assertEqual(len(item["alternatives"]), 1)
        alternative = item["alternatives"][0]
        self.assertEqual(alternative["recipe_id"], aid)
        self.assertEqual(alternative["servings"], 2.4)
        self.assertEqual(alternative["age_group_counts"], {"adult": 0, "elementary": 2, "preschool": 1})
        self.assertEqual(set(alternative["member_ids"]), {str(m.id) for m in children[:3]})
        self.assertEqual(item["stock_uses"], [u.model_dump(mode="json") for u in generated.stock_uses])
        self.db.get(FamilyMember, children[0].id).age_group = "adult"
        self.db.commit()
        self.assertEqual(self.get().json()["proposal"]["suggestions"][0]["alternatives"], item["alternatives"])

    async def test_fractional_per_meal_water_remains_numeric_without_rounding_again(self):
        recipe = self.db.get(Recipe, self.recipe_ids["R002"])
        original = recipe.servings, recipe.cooking_water_ml
        recipe.servings, recipe.cooking_water_ml = 3, 1
        self.db.commit()
        try:
            self.stock_for("R002")
            self.selections = [self.selection("R002", day=1, meal=m) for m in ("breakfast", "dinner")]
            result = await self.generate_internal(kind="three_days")
            self.assertEqual(result.domain_status, "verified")
            response = self.get("/v1/meal-plans")
            self.assertEqual(response.status_code, 200, response.text)
            proposal = response.json()["proposal"]
            self.assertEqual(proposal["cooking_water_ml"], 1)
            for meal in proposal["meals"]:
                self.assertIsInstance(meal["cooking_water_ml"], float)
                self.assertAlmostEqual(meal["cooking_water_ml"], 1 / 3)
                detail = self.client.get(
                    "/v1/recipes/" + meal["recipe_id"],
                    params={"suggestion_id": meal["suggestion_id"]},
                    headers=self.headers,
                )
                self.assertEqual(detail.json()["suggestion"]["cooking_water_ml"], meal["cooking_water_ml"])
        finally:
            self.db.rollback()
            recipe = self.db.get(Recipe, self.recipe_ids["R002"], populate_existing=True)
            recipe.servings, recipe.cooking_water_ml = original
            self.db.commit()

    async def test_master_update_and_expiry_during_get_do_not_mix_database_snapshots(self):
        self.stock_for("R019")
        generated = (await self.public()).suggestions[0]
        recipe = self.db.get(Recipe, int(generated.recipe_id))
        original_name = recipe.name
        fired = False

        def replace_after_parent(conn, cursor, statement, parameters, context, executemany):
            nonlocal fired
            if not fired and "ORDER BY MEAL_PLANS.ID DESC" in statement.upper():
                fired = True
                with Session(self.engine) as db:
                    db.execute(text("SET LOCAL lock_timeout = '2s'"))
                    db.execute(update(Recipe).where(Recipe.id == recipe.id).values(name="更新後の合成料理名"))
                    db.execute(
                        update(MealPlan)
                        .where(MealPlan.household_id == self.household_id)
                        .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
                    )
                    db.commit()

        event.listen(self.engine, "after_cursor_execute", replace_after_parent)
        try:
            response = self.get()
            self.assertTrue(fired)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["proposal"]["suggestions"][0]["recipe_name"], original_name)
            self.assertEqual(self.get().status_code, 409)
        finally:
            event.remove(self.engine, "after_cursor_execute", replace_after_parent)
            with Session(self.engine) as db:
                db.execute(update(Recipe).where(Recipe.id == recipe.id).values(name=original_name))
                db.commit()

    async def test_session_close_failure_prevents_success_response_and_hides_database_detail(self):
        from core.errors import ApiException
        from sqlalchemy.exc import OperationalError

        class FailingCloseSession(Session):
            def close(session):
                super().close()
                raise OperationalError("SYNTHETIC_PRIVATE_SQL", {}, RuntimeError("SYNTHETIC_PRIVATE_PARAMETER"))

        service = MealProposalPublicReadService(session_factory=lambda: FailingCloseSession(self.engine))
        with self.assertRaises(ApiException) as caught:
            service.get_today(self.user)
        self.assertEqual((caught.exception.status_code, caught.exception.code), (500, "INTERNAL_SERVER_ERROR"))
        self.assertNotIn("SYNTHETIC_PRIVATE", str(caught.exception))

    async def test_positive_shortages_match_detail_without_rounding_material_amounts(self):
        self.stock_for("R019", quantity=1)
        self.db.add(FamilyMember(household_id=self.household_id, age_group="preschool", sort_order=2))
        self.db.commit()
        generated = (await self.public()).suggestions[0]
        response = self.get()
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()["proposal"]["suggestions"][0]
        self.assertTrue(any(s["missing_quantity"] > 0 for s in item["shortages"]))
        self.assertTrue(all(isinstance(s["missing_quantity"], (int, float)) for s in item["shortages"]))
        self.assertEqual(
            item["additional_ingredients"], [a.model_dump(mode="json") for a in generated.additional_ingredients]
        )
        detail = self.client.get(
            "/v1/recipes/" + item["recipe_id"], params={"suggestion_id": item["suggestion_id"]}, headers=self.headers
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["suggestion"]["shortages"], item["shortages"])
        self.assertEqual(detail.json()["suggestion"]["additional_ingredients"], item["additional_ingredients"])
