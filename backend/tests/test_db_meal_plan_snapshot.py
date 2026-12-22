"""マイグレーション 0015(DB設計 v1.1)のテスト。

meal_plan_items.calculation_snapshot(提案したときの計算の写し)と、
meal_plan_stock_uses.expected_stock_version(「作った」でくらべる在庫の version)を確かめる。#138
TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class MealPlanSnapshotMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # database.py は import したときに DATABASE_URL を読むので、先に入れかえる
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine

        from database import get_database_url

        cls.command = command
        cls.config = Config(str(BACKEND_DIR / "alembic.ini"))
        command.downgrade(cls.config, "base")
        command.upgrade(cls.config, "head")
        cls.engine = create_engine(get_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from models import Household, Recipe

        self.session = Session(self.engine)
        self.household = Household()
        self.recipe = Recipe(
            code="test_snapshot_curry", name="さばカレー", servings=2, cook_minutes=15,
            steps=["お湯をわかす", "あたためる"], cooking_method="湯せん", uses_fire=True,
            uses_cooking_water=True, cooking_water_ml=500, has_staple=True, has_protein=True,
            has_vegetable=False,
        )
        self.session.add_all([self.household, self.recipe])
        self.session.flush()

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    # --- 手伝い ---

    def master_id(self, model, code):
        from sqlalchemy import select

        return self.session.scalar(select(model.id).where(model.code == code))

    def assert_rejected(self, obj):
        from sqlalchemy.exc import IntegrityError

        savepoint = self.session.begin_nested()
        self.session.add(obj)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def three_day_item(self, **overrides):
        from models import MealPlan, MealPlanItem

        plan = MealPlan(household_id=self.household.id, kind="three_days", status="success",
                        requested_meals=9, planned_meals=1)
        self.session.add(plan)
        self.session.flush()
        values = {"meal_plan_id": plan.id, "day": 1, "meal": "breakfast", "recipe_id": self.recipe.id,
                  "servings": Decimal("2.0")}
        values.update(overrides)
        return MealPlanItem(**values)

    def stock_use(self, item, **overrides):
        from models import Category, MealPlanStockUse, StockItem, Unit

        stock = StockItem(household_id=self.household.id, name="さば缶",
                          category_id=self.master_id(Category, "fish"), quantity_type="count", quantity=3,
                          unit_id=self.master_id(Unit, "can"), expires_on=date(2027, 7, 31))
        self.session.add(stock)
        self.session.flush()
        values = {"meal_plan_item_id": item.id, "stock_item_id": stock.id, "stock_version": 1,
                  "quantity": 1, "stock_name": "さば缶"}
        values.update(overrides)
        return MealPlanStockUse(**values)

    # --- calculation_snapshot ---

    def test_snapshot_keeps_json_object(self):
        snapshot = {"schema_version": 1, "main_member_ids": ["11", "12"],
                    "extra_ingredients": [{"name": "水", "amount": "200", "unit_code": "ml"}],
                    "cooking_water_ml": 200}
        item = self.three_day_item(calculation_snapshot=snapshot)
        self.session.add(item)
        self.session.flush()
        self.session.expire(item)
        self.assertEqual(item.calculation_snapshot, snapshot)

    def test_snapshot_can_be_null(self):
        item = self.three_day_item()
        self.session.add(item)
        self.session.flush()
        self.assertIsNone(item.calculation_snapshot)

    def test_snapshot_must_be_object(self):
        for value in (["a"], "text", 1):
            with self.subTest(value=value):
                self.assert_rejected(self.three_day_item(calculation_snapshot=value))

    # --- expected_stock_version ---

    def test_expected_version_can_move_forward(self):
        item = self.three_day_item()
        self.session.add(item)
        self.session.flush()
        use = self.stock_use(item, stock_version=1, expected_stock_version=1)
        self.session.add(use)
        self.session.flush()
        use.expected_stock_version = 3  # 前の食事を作ったあと
        self.session.flush()
        self.session.expire(use)
        self.assertEqual((use.stock_version, use.expected_stock_version), (1, 3))

    def test_expected_version_can_be_null(self):
        # NULL のときは stock_version でくらべる(今の #136 と同じ)
        item = self.three_day_item()
        self.session.add(item)
        self.session.flush()
        use = self.stock_use(item)
        self.session.add(use)
        self.session.flush()
        self.assertIsNone(use.expected_stock_version)

    def test_expected_version_must_be_positive_and_not_before_stock_version(self):
        item = self.three_day_item()
        self.session.add(item)
        self.session.flush()
        self.assert_rejected(self.stock_use(item, stock_version=None, expected_stock_version=0))
        self.assert_rejected(self.stock_use(item, stock_version=3, expected_stock_version=2))

    # --- マイグレーション ---

    def test_upgrade_copies_stock_version_and_downgrade_removes_columns(self):
        from sqlalchemy import inspect, text

        # 戻す前に、setUp で開いた作業を閉じる(households を変えるマイグレーション 0016 が、ロックを待ち続けないように。
        # ほかの downgrade のテストと同じ・#40 ひとみ)
        self.session.close()
        try:
            self.command.downgrade(self.config, "0014")
            columns = {c["name"] for c in inspect(self.engine).get_columns("meal_plan_stock_uses")}
            self.assertNotIn("expected_stock_version", columns)
            columns = {c["name"] for c in inspect(self.engine).get_columns("meal_plan_items")}
            self.assertNotIn("calculation_snapshot", columns)

            # 0014 のときの行は、0015 で expected_stock_version = stock_version になる
            with self.engine.begin() as conn:
                hid = conn.scalar(text("INSERT INTO households DEFAULT VALUES RETURNING id"))
                rid = conn.scalar(text(
                    "INSERT INTO recipes (code, name, servings, cook_minutes, steps, cooking_method, uses_fire,"
                    " uses_cooking_water, cooking_water_ml, has_staple, has_protein, has_vegetable)"
                    " VALUES ('test_snapshot_old', 'さば', 2, 5, '[]', '湯せん', true, true, 100, true, true, false)"
                    " RETURNING id"))
                pid = conn.scalar(text(
                    "INSERT INTO meal_plans (household_id, kind, status) VALUES (:h, 'today', 'success')"
                    " RETURNING id"), {"h": hid})
                iid = conn.scalar(text(
                    "INSERT INTO meal_plan_items (meal_plan_id, rank, recipe_id, servings)"
                    " VALUES (:p, 1, :r, 2) RETURNING id"), {"p": pid, "r": rid})
                conn.execute(text(
                    "INSERT INTO meal_plan_stock_uses (meal_plan_item_id, stock_version, quantity, stock_name)"
                    " VALUES (:i, 4, 1, 'さば缶'), (:i, NULL, NULL, 'お米')"), {"i": iid})
            self.command.upgrade(self.config, "head")
            with self.engine.begin() as conn:
                rows = conn.execute(text(
                    "SELECT stock_version, expected_stock_version FROM meal_plan_stock_uses"
                    " WHERE meal_plan_item_id = :i ORDER BY id"), {"i": iid}).all()
                self.assertEqual([tuple(r) for r in rows], [(4, 4), (None, None)])
                conn.execute(text("DELETE FROM households WHERE id = :h"), {"h": hid})
                conn.execute(text("DELETE FROM meal_plans WHERE id = :p"), {"p": pid})
                conn.execute(text("DELETE FROM recipes WHERE id = :r"), {"r": rid})
        finally:
            self.command.upgrade(self.config, "head")
