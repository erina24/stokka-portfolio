"""Public GET through main.app, synthetic persisted data on disposable PostgreSQL."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import importlib
import os
from pathlib import Path
import unittest
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from models import (Category, FamilyMember, Household, MealPlan, MealPlanAlternative,
                    MealPlanAlternativeMember, MealPlanItem, MealPlanStockUse, Recipe,
                    RecipeIngredient, StockItem, Unit)
from core import auth
from services.account_repository import SqlAccountRepository

with mock.patch.dict(os.environ, {
    "DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused",
    "REDIS_URL": "redis://localhost:6379/0",
}):
    main = importlib.import_module("main")
    from routers import recipe_detail

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "Requires disposable TEST_DATABASE_URL")
class RecipeDetailPublicDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config
        cls.engine = create_engine(make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        suffix = uuid4().hex
        self.uids = {key: f"detail-public-{suffix}-{key}" for key in ("a", "b", "new")}
        with Session(self.engine) as db:
            repo = SqlAccountRepository(db)
            self.a, _ = repo.create_if_absent(self.uids["a"], None)
            self.b, _ = repo.create_if_absent(self.uids["b"], None)
        self.recipe_ids = []
        with Session(self.engine, expire_on_commit=False) as db:
            self.unit = db.scalar(select(Unit).where(Unit.code == "can"))
            category = db.scalar(select(Category).where(Category.code == "fish"))
            self.recipe, self.alt = [Recipe(
                code=f"detail-public-{suffix}-{n}", name=f"料理{n}", servings=2, cook_minutes=0,
                steps=["  順序と文面を保持  ", "仕上げ"], cooking_method="非加熱", uses_fire=False,
                uses_microwave=False, uses_cooking_water=False, cooking_water_ml=0,
                has_staple=True, has_protein=False, has_vegetable=False, note=None,
            ) for n in range(2)]
            db.add_all([self.recipe, self.alt])
            db.flush()
            self.recipe_ids = [self.recipe.id, self.alt.id]
            db.add_all([
                RecipeIngredient(recipe_id=self.recipe.id, name="分量を保持", from_stock=False,
                                 amount=Decimal("0.01"), unit_id=self.unit.id),
                RecipeIngredient(recipe_id=self.recipe.id, name="量不明", from_stock=False,
                                 amount=None, unit_id=None),
            ])
            self.stock = StockItem(household_id=self.a.household_id, name="現在の商品名", category_id=category.id,
                                   quantity_type="count", quantity=3, unit_id=self.unit.id,
                                   expires_on=date(2028, 1, 31), expiry_precision="month", version=5)
            self.member = FamilyMember(household_id=self.a.household_id, age_group="adult")
            db.add_all([self.stock, self.member])
            db.commit()
        self.addCleanup(self.cleanup_fixtures)

        def get_test_db():
            # Exercise the production dependency, including its read snapshot
            # and safe Session close boundary, with a dedicated engine.
            with Session(self.engine) as db:
                yield db
        patcher = mock.patch.object(recipe_detail, "get_db", get_test_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": self.uids[token]})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(main.app, raise_server_exceptions=True)
        self.addCleanup(self.client.close)

    def cleanup_fixtures(self):
        with Session(self.engine) as db:
            db.execute(delete(Household).where(Household.id.in_([self.a.household_id, self.b.household_id])))
            db.execute(delete(Recipe).where(Recipe.id.in_(self.recipe_ids)))
            db.commit()

    def plan(self, kind="today", mode="normal", expires_at=None, unknown=False, household_id=None):
        with Session(self.engine, expire_on_commit=False) as db:
            plan = MealPlan(household_id=household_id or self.a.household_id, kind=kind, mode=mode,
                            status="success" if kind == "today" else "partial", expires_at=expires_at,
                            cooking_water_ml=1234 if kind == "three_days" else None,
                            requested_meals=9 if kind == "three_days" else None,
                            planned_meals=2 if kind == "three_days" else None)
            first = MealPlanItem(recipe_id=self.recipe.id, servings=Decimal("1.8"),
                                 rank=1 if kind == "today" else None, day=1 if kind == "three_days" else None,
                                 meal="breakfast" if kind == "three_days" else None)
            second = MealPlanItem(recipe_id=self.recipe.id, servings=Decimal("2.0"),
                                  rank=2 if kind == "today" else None, day=1 if kind == "three_days" else None,
                                  meal="lunch" if kind == "three_days" else None)
            plan.items = [first, second]
            db.add(plan)
            db.flush()
            first.stock_uses = [MealPlanStockUse(
                stock_item_id=self.stock.id, stock_version=1, quantity=None if unknown else 2,
                calculation_status="unknown" if unknown else "verified", stock_name="提案時の商品名",
                expires_on=None, expiry_precision=None, unit_id=self.unit.id)]
            second.stock_uses = [MealPlanStockUse(
                stock_item_id=self.stock.id, stock_version=2, quantity=7, stock_name="別の1食",
                expires_on=date(2027, 4, 30), expiry_precision="month", unit_id=self.unit.id)]
            first.alternatives = [MealPlanAlternative(recipe_id=self.alt.id, servings=Decimal("0.8"),
                                                      display_reason="苦手な人はこちら", members=[
                MealPlanAlternativeMember(family_member_id=self.member.id)])]
            db.commit()
            return first.id, second.id, plan.id

    def get(self, suggestion_id=None, token="a", recipe_id=None):
        url = f"/v1/recipes/{recipe_id or self.recipe.id}"
        if suggestion_id is not None:
            url += f"?suggestion_id={suggestion_id}"
        return self.client.get(url, headers={"Authorization": f"Bearer {token}"})

    def test_master_before_bootstrap_preserves_decimal_null_order_and_equipment(self):
        result = self.get(token="new")
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertEqual((data["recipe_id"], data["servings"], data["cooking_minutes"]), (str(self.recipe.id), 2, 0))
        self.assertIsNone(data["suggestion"])
        self.assertEqual(data["ingredients"][0]["amount"], 0.01)
        self.assertIsInstance(data["ingredients"][0]["amount"], float)
        self.assertEqual(data["ingredients"][0]["quantity_text"], "0.01缶")
        self.assertIsNone(data["ingredients"][1]["quantity_text"])
        self.assertIsNone(data["ingredients"][1]["amount"])
        self.assertEqual(data["steps"], self.recipe.steps)
        self.assertIsNone(data["note"])
        self.assertEqual((data["uses_fire"], data["uses_microwave"], data["cooking_water_ml"]), (False, False, 0))

    def test_each_mode_kind_returns_one_meal_saved_snapshot_and_not_plan_totals(self):
        for kind, mode in (("today", "normal"), ("three_days", "no_fire"), ("three_days", "no_cooking_water")):
            with self.subTest(kind=kind, mode=mode):
                first, _, _ = self.plan(kind=kind, mode=mode)
                result = self.get(first)
                self.assertEqual(result.status_code, 200, result.text)
                context = result.json()["suggestion"]
                self.assertEqual((context["suggestion_id"], context["mode"], context["kind"], context["servings"]),
                                 (str(first), mode, kind, 1.8))
                self.assertEqual(len(context["stock_uses"]), 1)
                use = context["stock_uses"][0]
                self.assertEqual((use["stock_id"], use["stock_version"], use["stock_name"], use["quantity"]),
                                 (str(self.stock.id), 1, "提案時の商品名", 2))
                self.assertIsNone(use["expires_on"])
                self.assertIsNone(use["expiry_precision"])
                self.assertIsNone(context["member_ids"])
                self.assertIsNone(context["shortages"])
                self.assertIsNone(context["additional_ingredients"])
                self.assertIsNone(context["cooking_water_ml"])
                self.assertEqual(context["alternatives"][0]["member_ids"], [str(self.member.id)])
                self.assertNotIn("nickname", result.text)

    def test_unknown_quantity_and_deleted_stock_are_not_zero_or_fabricated_ids(self):
        first, _, _ = self.plan(unknown=True)
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.id == self.stock.id))
            db.commit()
        result = self.get(first)
        self.assertEqual(result.status_code, 200, result.text)
        use = result.json()["suggestion"]["stock_uses"][0]
        self.assertIsNone(use["stock_id"])
        self.assertIsNone(use["quantity"])
        self.assertEqual(use["calculation_status"], "unknown")
        self.assertEqual(use["stock_name"], "提案時の商品名")

    def test_not_found_other_household_and_recipe_mismatch_are_same_404(self):
        first, _, _ = self.plan()
        results = [self.get(first, token="b"), self.get(first, recipe_id=self.alt.id), self.get("9223372036854775807")]
        for result in results:
            self.assertEqual(result.status_code, 404, result.text)
            self.assertEqual(result.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        self.assertTrue(all(result.json() == results[0].json() for result in results))
        self.assertEqual(self.get(recipe_id="9223372036854775807").status_code, 404)

    def test_context_requires_bootstrap_but_master_does_not(self):
        first, _, _ = self.plan()
        result = self.get(first, token="new")
        self.assertEqual(result.status_code, 404)
        self.assertEqual(result.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")

    def test_expiry_no_fixed_ttl_and_future_deadline(self):
        for delta, expected in ((-1, 409), (0, 409), (60, 200)):
            first, _, _ = self.plan(expires_at=datetime.now(timezone.utc) + timedelta(seconds=delta))
            result = self.get(first)
            self.assertEqual(result.status_code, expected, result.text)
            if expected == 409:
                self.assertEqual(result.json()["error"]["code"], "SUGGESTION_EXPIRED")
        first, _, plan_id = self.plan()
        with Session(self.engine) as db:
            db.execute(update(MealPlan).where(MealPlan.id == plan_id).values(
                created_at=datetime(2000, 1, 1, tzinfo=timezone.utc)))
            db.commit()
        self.assertEqual(self.get(first).status_code, 200)

    def test_corrupt_cross_household_stock_reference_is_not_exposed(self):
        first, _, _ = self.plan(household_id=self.b.household_id)
        # Remove the unrelated alternative member violation to exercise stock ownership.
        with Session(self.engine) as db:
            db.execute(delete(MealPlanAlternative).where(MealPlanAlternative.meal_plan_item_id == first))
            db.commit()
        result = self.get(first, token="b")
        self.assertEqual(result.status_code, 500)
        self.assertNotIn("提案時の商品名", result.text)

    def test_null_snapshot_version_and_units_remain_explicit_null(self):
        first, _, _ = self.plan(unknown=True)
        with Session(self.engine) as db:
            db.execute(update(MealPlanStockUse).where(MealPlanStockUse.meal_plan_item_id == first).values(
                stock_version=None, unit_id=None))
            db.commit()
        use = self.get(first).json()["suggestion"]["stock_uses"][0]
        self.assertIsNone(use["stock_version"])
        self.assertIsNone(use["unit_code"])
        self.assertIsNone(use["quantity"])

    def test_corrupt_alternative_member_scope_is_a_safe_failure(self):
        first, _, _ = self.plan(household_id=self.b.household_id)
        result = self.get(first, token="b")
        self.assertEqual(result.status_code, 500)
        self.assertNotIn(str(self.member.id), result.json()["error"]["message"])

    def test_read_snapshot_does_not_mix_concurrent_expiry_and_master_edit(self):
        first, _, plan_id = self.plan()
        changed = False
        def change_in_another_session(conn, cursor, statement, parameters, context, executemany):
            nonlocal changed
            if changed or not statement.startswith("SELECT") or "JOIN meal_plans" not in statement:
                return
            changed = True
            with Session(self.engine) as other:
                other.execute(update(MealPlan).where(MealPlan.id == plan_id).values(
                    expires_at=datetime.now(timezone.utc)))
                other.execute(update(Recipe).where(Recipe.id == self.recipe.id).values(name="更新後の料理"))
                other.commit()
        event.listen(self.engine, "after_cursor_execute", change_in_another_session)
        try:
            response = self.get(first)
        finally:
            event.remove(self.engine, "after_cursor_execute", change_in_another_session)
        self.assertTrue(changed)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["name"], "料理0")
        # A read never extends the proposal's life: the next read observes the
        # committed invalidation; completion retains its own conflict checks.
        self.assertEqual(self.get(first).status_code, 409)

    def test_master_maximum_amount_and_relation_metadata_are_public(self):
        from models import FoodTag, RecipeAlternative, RecipeTag
        suffix = uuid4().hex[:12]
        tag_code = f"detail_{suffix}"
        with Session(self.engine) as db:
            db.add(RecipeIngredient(recipe_id=self.recipe.id, name="上限の材料", from_stock=False,
                                    amount=Decimal("9999.99"), unit_id=self.unit.id))
            tag = FoodTag(code=tag_code, name="料理のタグ", kind="flavor", group_code=None)
            db.add(tag)
            db.flush()
            db.add(RecipeTag(recipe_id=self.recipe.id, tag_code=tag.code))
            db.add(RecipeAlternative(recipe_id=self.recipe.id, alternative_recipe_id=self.alt.id,
                                     dislike_tag_code=tag.code))
            db.commit()
        try:
            data = self.get().json()
            self.assertEqual(data["ingredients"][-1]["amount"], 9999.99)
            self.assertEqual(data["ingredients"][-1]["quantity_text"], "9999.99缶")
            self.assertEqual(data["tags"][0]["code"], tag_code)
            self.assertIsNone(data["tags"][0]["group_code"])
            self.assertEqual(data["alternatives"][0]["recipe_id"], str(self.alt.id))
            self.assertEqual(data["alternatives"][0]["dislike_tag_code"], tag_code)
        finally:
            with Session(self.engine) as db:
                db.execute(delete(RecipeAlternative).where(RecipeAlternative.recipe_id == self.recipe.id))
                db.execute(delete(RecipeTag).where(RecipeTag.recipe_id == self.recipe.id))
                db.execute(delete(FoodTag).where(FoodTag.code == tag_code))
                db.commit()

    def test_detailed_read_emits_no_insert_update_delete_or_commit(self):
        first, _, _ = self.plan()
        statements = []
        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement.lstrip().split()[0].upper())
        event.listen(self.engine, "before_cursor_execute", record)
        try:
            self.assertEqual(self.get(first).status_code, 200)
        finally:
            event.remove(self.engine, "before_cursor_execute", record)
        self.assertFalse({"INSERT", "UPDATE", "DELETE", "COMMIT"}.intersection(statements), statements)
        self.assertIn("SET", statements)

    def set_calculation_snapshot(self, suggestion_id, **changes):
        snapshot = dict(schema_version=1, member_ids=[str(self.member.id)],
                        additional_ingredients=[dict(name="追加材料", quantity_text="0.01 g")],
                        shortages=[dict(name="追加材料", missing_quantity="0.01", unit_code="g",
                                        calculation_status="verified")], cooking_water_ml="0.25")
        snapshot.update(changes)
        with Session(self.engine) as db:
            db.execute(update(MealPlanItem).where(MealPlanItem.id == suggestion_id)
                       .values(calculation_snapshot=snapshot))
            db.commit()

    def test_calculation_snapshot_returns_display_types_and_keeps_master_separate(self):
        first, _, _ = self.plan()
        self.set_calculation_snapshot(first)
        response = self.get(first)
        self.assertEqual(response.status_code, 200, response.text)
        context = response.json()["suggestion"]
        self.assertEqual(context["member_ids"], [str(self.member.id)])
        self.assertEqual(context["additional_ingredients"], [{"name": "追加材料", "quantity_text": "0.01g"}])
        self.assertEqual(context["shortages"], [{"name": "追加材料", "missing_quantity": 0.01,
                                               "unit_code": "g", "calculation_status": "verified"}])
        self.assertEqual(context["cooking_water_ml"], 0.25)
        self.assertEqual(response.json()["cooking_water_ml"], 0)
        self.assertNotIn("schema_version", context)
        self.assertNotIn("ingredient_id", context["additional_ingredients"][0])

    def test_snapshot_unknown_water_and_shortage_are_null_not_zero(self):
        first, _, _ = self.plan()
        self.set_calculation_snapshot(first, cooking_water_ml=None,
            additional_ingredients=[dict(name="量不明", quantity_text="量の確認が必要です。調理後に残量を手動で更新してください")],
            shortages=[dict(name="量不明", missing_quantity=None, unit_code=None, calculation_status="unknown")])
        response = self.get(first)
        self.assertEqual(response.status_code, 200, response.text)
        context = response.json()["suggestion"]
        self.assertIsNone(context["cooking_water_ml"])
        self.assertEqual(context["additional_ingredients"][0]["quantity_text"],
                         "量の確認が必要です。調理後に残量を手動で更新してください")
        self.assertIsNone(context["shortages"][0]["missing_quantity"])
        self.assertEqual(context["shortages"][0]["calculation_status"], "unknown")

    def test_legacy_duplicate_snapshot_is_not_deduplicated_or_rewritten(self):
        first, _, _ = self.plan()
        warning = dict(name="シリアル", quantity_text="量の確認が必要です。調理後に残量を手動で更新してください")
        shortage = dict(name="シリアル", missing_quantity=None, unit_code="bag", calculation_status="unknown")
        self.set_calculation_snapshot(first,
            additional_ingredients=[warning, warning, dict(name="追加材料", quantity_text="1.080 can")],
            shortages=[shortage, shortage, dict(name="追加材料", missing_quantity="1.080",
                                               unit_code="can", calculation_status="verified")])
        with Session(self.engine) as db:
            before = db.get(MealPlanItem, first).calculation_snapshot
        response = self.get(first)
        self.assertEqual(response.status_code, 200, response.text)
        context = response.json()["suggestion"]
        self.assertEqual(context["additional_ingredients"][:2], [warning, warning])
        self.assertEqual(context["additional_ingredients"][2], dict(name="追加材料", quantity_text="2缶"))
        self.assertEqual(len(context["shortages"]), 3)
        with Session(self.engine) as db:
            self.assertEqual(db.get(MealPlanItem, first).calculation_snapshot, before)

    def test_existing_snapshot_messages_are_reformatted_from_structured_shortages(self):
        first, _, _ = self.plan()
        self.set_calculation_snapshot(first,
            additional_ingredients=[dict(name="単位つき", quantity_text="1.080 can")],
            shortages=[dict(name="単位つき", missing_quantity="1.080", unit_code="can",
                            calculation_status="verified")])

        response = self.get(first)
        self.assertEqual(response.status_code, 200, response.text)
        context = response.json()["suggestion"]

        self.assertEqual(context["additional_ingredients"],
                         [{"name": "単位つき", "quantity_text": "2缶"}])
        self.assertEqual(context["shortages"][0]["missing_quantity"], 1.08)

    def test_missing_snapshot_unit_master_falls_back_without_rewriting_snapshot(self):
        first, _, _ = self.plan()
        stored_text = "1.080 deleted_unit"
        self.set_calculation_snapshot(first,
            additional_ingredients=[dict(name="単位つき", quantity_text=stored_text)],
            shortages=[dict(name="単位つき", missing_quantity="1.080", unit_code="deleted_unit",
                            calculation_status="verified")])
        with Session(self.engine) as db:
            stored_before = db.get(MealPlanItem, first).calculation_snapshot

        response = self.get(first)

        self.assertEqual(response.status_code, 200, response.text)
        context = response.json()["suggestion"]
        self.assertEqual(context["additional_ingredients"],
                         [{"name": "単位つき", "quantity_text": stored_text}])
        self.assertEqual(context["shortages"][0]["missing_quantity"], 1.08)
        with Session(self.engine) as db:
            self.assertEqual(db.get(MealPlanItem, first).calculation_snapshot, stored_before)

    def test_snapshot_unit_database_failure_returns_sanitized_error_without_rewriting(self):
        first, _, _ = self.plan()
        self.set_calculation_snapshot(first)
        with Session(self.engine) as db:
            stored_before = db.get(MealPlanItem, first).calculation_snapshot

        with mock.patch('services.recipe_detail_public.load_unit_names',
                        side_effect=SQLAlchemyError("synthetic private database detail")):
            response = self.get(first)

        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
        self.assertNotIn("synthetic private database detail", response.text)
        with Session(self.engine) as db:
            self.assertEqual(db.get(MealPlanItem, first).calculation_snapshot, stored_before)

    def test_snapshot_deleted_members_filtered_without_rewriting_json(self):
        first, _, _ = self.plan()
        self.set_calculation_snapshot(first)
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.id == self.member.id))
            db.commit()
        response = self.get(first)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["suggestion"]["member_ids"], [])
        with Session(self.engine) as db:
            self.assertEqual(db.get(MealPlanItem, first).calculation_snapshot["member_ids"], [str(self.member.id)])

    def test_snapshot_foreign_members_and_unsupported_schema_are_safe_errors(self):
        first, _, _ = self.plan()
        with Session(self.engine, expire_on_commit=False) as db:
            member = FamilyMember(household_id=self.b.household_id, age_group="adult")
            db.add(member)
            db.commit()
        for changes in (dict(member_ids=[str(member.id)]), dict(schema_version=2),
                        dict(shortages=[dict(name="bad", missing_quantity=None,
                                             unit_code=None, calculation_status="verified")])):
            self.set_calculation_snapshot(first, **changes)
            response = self.get(first)
            self.assertEqual(response.status_code, 500)
            self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
            self.assertNotIn("追加材料", response.text)

    def test_expected_version_is_public_stock_version_and_original_db_value_is_preserved(self):
        first, _, _ = self.plan(kind="three_days", mode="no_fire")
        with Session(self.engine) as db:
            db.execute(update(MealPlanStockUse).where(MealPlanStockUse.meal_plan_item_id == first)
                       .values(expected_stock_version=4))
            db.commit()
        response = self.get(first)
        self.assertEqual(response.status_code, 200, response.text)
        use = response.json()["suggestion"]["stock_uses"][0]
        self.assertEqual(use["stock_version"], 4)
        self.assertNotIn("expected_stock_version", use)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(MealPlanStockUse.stock_version).where(
                MealPlanStockUse.meal_plan_item_id == first)), 1)
            db.execute(update(MealPlanStockUse).where(MealPlanStockUse.meal_plan_item_id == first)
                       .values(expected_stock_version=None))
            db.commit()
        self.assertEqual(self.get(first).json()["suggestion"]["stock_uses"][0]["stock_version"], 1)


if __name__ == "__main__":
    unittest.main()
