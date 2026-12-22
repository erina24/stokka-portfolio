"""#161 snapshot persistence + serialized one-time cooking, disposable DB only."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import select, update, delete, event, null
from sqlalchemy.orm import Session

from models import FamilyMember, MemberDislike, Recipe, Household, MealPlan, MealPlanItem, MealPlanStockUse
from services.meal_proposal_storage import MealProposalStore
from tests import test_cook_completion_db as cook_fixtures
from tests import test_meal_suggestions_db as snapshot_fixtures


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class SnapshotPersistenceTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(snapshot_fixtures.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(snapshot_fixtures.TodayPublicDatabaseTests.tearDownClass.__func__)
    asyncSetUp = snapshot_fixtures.TodayPublicDatabaseTests.asyncSetUp
    asyncTearDown = snapshot_fixtures.TodayPublicDatabaseTests.asyncTearDown
    selection = snapshot_fixtures.TodayPublicDatabaseTests.selection
    stock_for = snapshot_fixtures.TodayPublicDatabaseTests.stock_for
    water_stock = snapshot_fixtures.TodayPublicDatabaseTests.water_stock
    public = snapshot_fixtures.TodayPublicDatabaseTests.public
    generate_internal = snapshot_fixtures.TodayPublicDatabaseTests.generate_internal

    async def test_saved_snapshot_roundtrip_and_initial_expected_versions(self):
        self.stock_for("R019")
        response = await self.public()
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_suggestion(response.suggestions[0].suggestion_id)
            snapshot = saved.calculation_snapshot
            self.assertIsNotNone(snapshot)
            self.assertEqual(snapshot.schema_version, 2)
            self.assertEqual(snapshot.member_ids, (str(self.adult.id),))
            self.assertEqual(snapshot.additional_ingredients, ())
            self.assertEqual(snapshot.shortages, ())
            self.assertEqual(snapshot.cooking_water_ml, Decimal("0"))
            raw = db.get(MealPlanItem, int(saved.suggestion_id)).calculation_snapshot
            self.assertNotIn("stock_uses", raw)
            self.assertNotIn("stock_version", str(raw))
            self.assertNotIn("nickname", str(raw))
            for use in saved.stock_uses:
                self.assertEqual(use.expected_stock_version, use.stock_version)

    async def test_shortage_and_unknown_are_saved_without_zero_substitution(self):
        rows = self.stock_for("R019")
        self.db.delete(rows[-1])
        self.db.commit()
        response = await self.public()
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_suggestion(response.suggestions[0].suggestion_id)
            self.assertTrue(saved.calculation_snapshot.additional_ingredients)
            self.assertTrue(saved.calculation_snapshot.shortages)
            self.assertGreater(saved.calculation_snapshot.shortages[0].missing_quantity, 0)

    async def test_bulk_unknown_is_null_and_snapshot_is_display_only(self):
        rows = self.stock_for("R019")
        bulk = rows[-1]
        bulk.quantity_type, bulk.quantity, bulk.unit_id, bulk.remaining_level = "bulk", None, None, "full"
        self.db.commit()
        response = await self.public()
        with Session(self.engine) as db:
            item = MealProposalStore(db, self.household_id).get_suggestion(response.suggestions[0].suggestion_id)
            self.assertTrue(
                any(
                    s.calculation_status == "unknown" and s.missing_quantity is None
                    for s in item.calculation_snapshot.shortages
                )
            )
            self.assertTrue(any(u.quantity is None for u in item.stock_uses))

    async def test_legacy_null_snapshot_and_member_deletion(self):
        self.stock_for("R019")
        response = await self.public()
        sid = response.suggestions[0].suggestion_id
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.id == self.adult.id))
            db.commit()
            item = MealProposalStore(db, self.household_id).get_suggestion(sid)
            self.assertEqual(item.calculation_snapshot.member_ids, ())
            raw = db.get(MealPlanItem, int(sid)).calculation_snapshot
            self.assertEqual(raw["member_ids"], [str(self.adult.id)])
            db.execute(update(MealPlanItem).where(MealPlanItem.id == int(sid)).values(calculation_snapshot=null()))
            db.commit()
            self.assertIsNone(MealProposalStore(db, self.household_id).get_suggestion(sid).calculation_snapshot)

    async def test_snapshot_member_scope_and_unsupported_schema_are_rejected(self):
        self.stock_for("R019")
        response = await self.public()
        sid = response.suggestions[0].suggestion_id
        with Session(self.engine) as db:
            other = Household()
            db.add(other)
            db.flush()
            member = FamilyMember(household_id=other.id, age_group="adult", sort_order=0)
            db.add(member)
            db.flush()
            row = db.get(MealPlanItem, int(sid))
            raw = dict(row.calculation_snapshot)
            raw["member_ids"] = [str(member.id)]
            row.calculation_snapshot = raw
            db.commit()
            with self.assertRaises(ValueError):
                MealProposalStore(db, self.household_id).get_suggestion(sid)
            raw["schema_version"] = 3
            raw["member_ids"] = []
            row.calculation_snapshot = dict(raw)
            db.commit()
            with self.assertRaises(ValueError):
                MealProposalStore(db, self.household_id).get_suggestion(sid)
            db.delete(other)
            db.commit()

    async def test_main_member_ids_exclude_alternative_members_and_infants(self):
        other = FamilyMember(household_id=self.household_id, age_group="adult", sort_order=2)
        infant = FamilyMember(household_id=self.household_id, age_group="infant", sort_order=3)
        self.db.add_all([other, infant])
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=other.id, kind="flavor", name="カレー", tag_code="curry"))
        self.db.commit()
        self.stock_for("R057", "R051")
        self.selections = [
            self.selection("R057", alternatives=[{"recipe_id": str(self.recipe_ids["R051"])}])
        ]
        response = await self.public()
        with Session(self.engine) as db:
            item = MealProposalStore(db, self.household_id).get_suggestion(response.suggestions[0].suggestion_id)
            self.assertEqual(item.calculation_snapshot.member_ids, (str(self.adult.id),))
            self.assertEqual(item.alternatives[0].member_ids, (str(other.id),))

    async def test_fractional_per_meal_water_is_not_rounded_or_replaced_by_plan_total(self):
        recipe = self.db.get(Recipe, self.recipe_ids["R002"])
        original = recipe.servings, recipe.cooking_water_ml
        recipe.servings, recipe.cooking_water_ml = 3, 1
        self.db.commit()
        try:
            self.stock_for("R002")
            self.selections = [self.selection("R002", day=1, meal=meal) for meal in ["breakfast", "dinner"]]
            result = await self.generate_internal(kind="three_days")
            self.assertEqual(result.domain_status, "verified")
            with Session(self.engine) as db:
                saved = MealProposalStore(db, self.household_id).get_plan(result.saved.plan_id)
                self.assertEqual(saved.cooking_water_ml, 1)
                self.assertEqual(
                    [i.calculation_snapshot.cooking_water_ml for i in saved.items],
                    [Decimal("0.3333333333333333333333333333")] * 2,
                )
        finally:
            self.db.rollback()
            recipe = self.db.get(Recipe, self.recipe_ids["R002"], populate_existing=True)
            recipe.servings, recipe.cooking_water_ml = original
            self.db.commit()


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class CookingContinuityTests(unittest.TestCase):
    setUpClass = classmethod(cook_fixtures.CookCompletionDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(cook_fixtures.CookCompletionDatabaseTests.tearDownClass.__func__)
    setUp = cook_fixtures.CookCompletionDatabaseTests.setUp
    tearDown = cook_fixtures.CookCompletionDatabaseTests.tearDown
    request = cook_fixtures.CookCompletionDatabaseTests.request
    add_stock = cook_fixtures.CookCompletionDatabaseTests.add_stock
    unit_id = cook_fixtures.CookCompletionDatabaseTests.unit_id
    complete = cook_fixtures.CookCompletionDatabaseTests.complete
    get_stock = cook_fixtures.CookCompletionDatabaseTests.get_stock
    cook_log_count = cook_fixtures.CookCompletionDatabaseTests.cook_log_count
    add_suggestion = cook_fixtures.CookCompletionDatabaseTests.add_suggestion

    def plan(self, stock, *, count=3, kind="three_days", legacy=False, household=None):
        with Session(self.engine) as db:
            parent = MealPlan(
                household_id=household or self.a.household_id,
                kind=kind,
                mode="normal",
                status="partial" if kind == "three_days" else "success",
                requested_meals=9 if kind == "three_days" else None,
                planned_meals=count if kind == "three_days" else None,
            )
            db.add(parent)
            db.flush()
            ids = []
            for n in range(count):
                item = MealPlanItem(
                    meal_plan_id=parent.id,
                    recipe_id=self.recipe.id,
                    servings=Decimal("2"),
                    **(
                        {"day": 1, "meal": ("breakfast", "lunch", "dinner")[n]}
                        if kind == "three_days"
                        else {"rank": n + 1}
                    ),
                )
                db.add(item)
                db.flush()
                ids.append(str(item.id))
                if stock:
                    db.add(
                        MealPlanStockUse(
                            meal_plan_item_id=item.id,
                            stock_item_id=int(stock["id"]),
                            stock_version=stock["version"],
                            expected_stock_version=None if legacy else stock["version"],
                            quantity=None if stock["quantity_type"] == "bulk" else 1,
                            calculation_status="unknown" if stock["quantity_type"] == "bulk" else "verified",
                            stock_name=stock["name"],
                            expires_on=stock["expires_on"],
                            expiry_precision=stock["expiry_precision"],
                            unit_id=self.unit_id(stock["unit_code"]),
                        )
                    )
            db.commit()
            return ids

    def test_reverse_order_advances_only_uncooked_uses_and_preserves_original(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock)
        current = stock
        first_body = None
        first_result = None
        for i in [2, 0, 1]:
            response, body = self.complete(ids[i], [current], key="slot-" + str(i))
            self.assertEqual(response.status_code, 200, response.text)
            if first_body is None:
                first_body, first_result = body, response.json()
            current = self.get_stock(stock)
        self.assertEqual((current["quantity"], current["version"]), (3, 4))
        replay = self.request("POST", f"/v1/recipes/{self.recipe.id}/complete", json=first_body)
        self.assertEqual(replay.json(), first_result)
        with Session(self.engine) as db:
            rows = list(
                db.scalars(
                    select(MealPlanStockUse)
                    .where(MealPlanStockUse.meal_plan_item_id.in_(map(int, ids)))
                    .order_by(MealPlanStockUse.meal_plan_item_id)
                )
            )
            self.assertEqual([r.stock_version for r in rows], [1, 1, 1])
            self.assertEqual([r.expected_stock_version for r in rows], [2, 3, 1])

    def test_recooking_with_new_key_is_rejected_even_without_stock(self):
        for kind in ["today", "three_days"]:
            sid = self.plan(None, count=1, kind=kind)[0]
            first, body = self.complete(sid, [], key="first-" + kind)
            second, _ = self.complete(sid, [], key="second-" + kind)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual((second.status_code, second.json()["error"]["code"]), (409, "SUGGESTION_ALREADY_COOKED"))
            self.assertEqual(
                self.request("POST", f"/v1/recipes/{self.recipe.id}/complete", json=body).json(), first.json()
            )

    def test_parallel_different_keys_cannot_double_cook_no_stock_slot(self):
        sid = self.plan(None, count=1)[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(lambda k: self.complete(sid, [], key=k)[0], ["parallel-a", "parallel-b"]))
        self.assertEqual(sorted(r.status_code for r in rows), [200, 409])
        self.assertEqual(self.cook_log_count(), 1)

    def test_external_edit_and_other_plan_are_not_followed(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2)
        other = self.plan(stock, count=1)[0]
        self.assertEqual(self.complete(other, [stock])[0].status_code, 200)
        changed = self.get_stock(stock)
        response, _ = self.complete(ids[0], [changed])
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (409, "STOCK_CONFLICT"))
        response = self.request(
            "PATCH", "/v1/stocks/" + stock["id"], json={"expected_version": changed["version"], "quantity": 6}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.complete(ids[1], [response.json()])[0].status_code, 409)

    def test_today_does_not_follow_other_candidate(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2, kind="today")
        self.assertEqual(self.complete(ids[0], [stock])[0].status_code, 200)
        response, _ = self.complete(ids[1], [self.get_stock(stock)])
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (409, "STOCK_CONFLICT"))

    def test_null_expected_legacy_fallback_can_follow_same_plan(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2, legacy=True)
        self.assertEqual(self.complete(ids[0], [stock])[0].status_code, 200)
        self.assertEqual(self.complete(ids[1], [self.get_stock(stock)])[0].status_code, 200)

    def test_stale_pending_expected_row_is_not_overwritten(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2)
        with Session(self.engine) as db:
            db.execute(
                update(MealPlanStockUse)
                .where(MealPlanStockUse.meal_plan_item_id == int(ids[1]))
                .values(expected_stock_version=9)
            )
            db.commit()
        self.assertEqual(self.complete(ids[0], [stock])[0].status_code, 200)
        with Session(self.engine) as db:
            value = db.scalar(
                select(MealPlanStockUse.expected_stock_version).where(MealPlanStockUse.meal_plan_item_id == int(ids[1]))
            )
            self.assertEqual(value, 9)

    def test_advance_failure_rolls_back_inventory_log_and_versions(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2)

        def fail(connection, cursor, statement, parameters, context, executemany):
            if statement.startswith("UPDATE meal_plan_stock_uses"):
                raise RuntimeError("synthetic advance failure")

        event.listen(self.engine, "before_cursor_execute", fail)
        try:
            response, _ = self.complete(ids[0], [stock])
        finally:
            event.remove(self.engine, "before_cursor_execute", fail)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.get_stock(stock)["quantity"], 6)
        self.assertEqual(self.cook_log_count(), 0)
        with Session(self.engine) as db:
            self.assertEqual(
                list(
                    db.scalars(
                        select(MealPlanStockUse.expected_stock_version).where(
                            MealPlanStockUse.meal_plan_item_id.in_(map(int, ids))
                        )
                    )
                ),
                [1, 1],
            )

    def test_parallel_different_meals_require_refreshed_client_version(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda sid: self.complete(sid, [stock])[0], ids))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        pending = ids[next(i for i, response in enumerate(responses) if response.status_code == 409)]
        self.assertEqual(self.complete(pending, [self.get_stock(stock)])[0].status_code, 200)
        self.assertEqual(self.get_stock(stock)["quantity"], 4)
        self.assertEqual(self.cook_log_count(), 2)

    def test_bulk_manual_levels_follow_versions_without_quantity_conversion(self):
        stock = self.add_stock(bulk=True)
        ids = self.plan(stock, count=2)
        first, _ = self.complete(ids[1], [stock], bulk=[(stock, "half")])
        self.assertEqual(first.status_code, 200, first.text)
        changed = self.get_stock(stock)
        second, _ = self.complete(ids[0], [changed], bulk=[(changed, "low")])
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(self.get_stock(stock)["remaining_level"], "low")

    def test_unknown_quantity_does_not_advance_or_deduct_but_prevents_recooking(self):
        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2)
        with Session(self.engine) as db:
            db.execute(
                update(MealPlanStockUse)
                .where(MealPlanStockUse.meal_plan_item_id.in_(map(int, ids)))
                .values(quantity=None, calculation_status="unknown")
            )
            db.commit()
        self.assertEqual(self.complete(ids[0], [])[0].status_code, 200)
        self.assertEqual(self.complete(ids[1], [])[0].status_code, 200)
        again, _ = self.complete(ids[0], [])
        self.assertEqual(again.json()["error"]["code"], "SUGGESTION_ALREADY_COOKED")
        self.assertEqual((self.get_stock(stock)["quantity"], self.get_stock(stock)["version"]), (6, 1))

    def test_other_household_cannot_cook_or_receive_version_advances(self):
        stock = self.add_stock(quantity=6)
        own = self.plan(stock, count=1)[0]
        other_stock = self.add_stock(token="b", quantity=6)
        other = self.plan(other_stock, count=1, household=self.b.household_id)[0]
        denied, _ = self.complete(own, [stock], token="b")
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(self.complete(own, [stock])[0].status_code, 200)
        with Session(self.engine) as db:
            self.assertEqual(
                db.scalar(
                    select(MealPlanStockUse.expected_stock_version).where(
                        MealPlanStockUse.meal_plan_item_id == int(other)
                    )
                ),
                1,
            )

    def test_advance_sql_failure_is_safe_api_error_and_rolls_back(self):
        from sqlalchemy.exc import OperationalError
        from core.errors import ApiException
        from schemas.cook_completion import CookCompleteRequest
        from services.cook_completion_service import CookCompletionService

        stock = self.add_stock(quantity=6)
        ids = self.plan(stock, count=2)

        def fail(connection, cursor, statement, parameters, context, executemany):
            if statement.startswith("UPDATE meal_plan_stock_uses"):
                raise OperationalError("PRIVATE-SQL", {"name": "PRIVATE-HOUSEHOLD"}, Exception("PRIVATE-DRIVER"))

        request = CookCompleteRequest.model_validate(
            {
                "suggestion_id": ids[0],
                "idempotency_key": "safe-sql",
                "expected_stock_versions": [{"stock_id": stock["id"], "version": stock["version"]}],
            }
        )
        event.listen(self.engine, "before_cursor_execute", fail)
        try:
            with Session(self.engine) as db:
                with self.assertRaises(ApiException) as caught:
                    CookCompletionService(db).complete(self.a.household_id, self.recipe.id, request)
                self.assertEqual(caught.exception.code, "INTERNAL_SERVER_ERROR")
                self.assertNotIn("PRIVATE-", str(caught.exception))
        finally:
            event.remove(self.engine, "before_cursor_execute", fail)
        self.assertEqual(self.get_stock(stock)["quantity"], 6)
        self.assertEqual(self.cook_log_count(), 0)
