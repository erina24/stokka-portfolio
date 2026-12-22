"""マイグレーション 0006(DB設計 v0.5)のテスト。

あとから変える数字(app_settings)・利用回数(photo_scans・suggestion_uses・usage_notices)・
食事提案の保存(meal_plans など)・「作った」の記録(cook_logs・cook_log_items)。
test_db_v04_additions.py と同じく、TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

NEW_TABLES = {
    "app_settings",
    "photo_scans",
    "suggestion_uses",
    "usage_notices",
    "meal_plans",
    "meal_plan_items",
    "meal_plan_alternatives",
    "meal_plan_stock_uses",
    "cook_logs",
    "cook_log_items",
    "meal_plan_unfilled_slots",
}


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class MealsUsageCookLogsMigrationTests(unittest.TestCase):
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
            code="test_saba_curry",
            name="さばカレー",
            servings=2,
            cook_minutes=15,
            steps=["お湯をわかす", "あたためる"],
            cooking_method="湯せん",
            uses_fire=True,
            uses_cooking_water=True,
            cooking_water_ml=500,
            has_staple=True,
            has_protein=True,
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
        """保存できないことを確かめる。セーブポイントで戻すので、前に入れた行は残る。"""
        from sqlalchemy.exc import IntegrityError

        savepoint = self.session.begin_nested()
        self.session.add(obj)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def stock(self, **overrides):
        from models import Category, StockItem, Unit

        values = {
            "household_id": self.household.id,
            "name": "さば缶",
            "category_id": self.master_id(Category, "fish"),
            "quantity_type": "count",
            "quantity": 2,
            "unit_id": self.master_id(Unit, "can"),
            "expires_on": date(2027, 7, 31),
        }
        values.update(overrides)
        return StockItem(**values)

    def meal_plan(self, **overrides):
        from models import MealPlan

        values = {"household_id": self.household.id, "kind": "today", "status": "success"}
        values.update(overrides)
        return MealPlan(**values)

    def item(self, plan, **overrides):
        from models import MealPlanItem

        # 保存ずみの提案には id でつなぐ(はじかれる行が plan.items に残らないように)
        parent = {"meal_plan_id": plan.id} if plan.id is not None else {"meal_plan": plan}
        values = {**parent, "rank": 1, "recipe_id": self.recipe.id, "servings": Decimal("2.8")}
        values.update(overrides)
        return MealPlanItem(**values)

    def cook_log(self, **overrides):
        from models import CookLog

        values = {
            "household_id": self.household.id,
            "recipe_id": self.recipe.id,
            "servings": Decimal("2.8"),
            "idempotency_key": "completion-001",
            "request_hash": "a" * 64,
            # 外部キーではないので、どんな数でも入る。提案につなぐときは同じ値にする
            "suggestion_id": overrides.get("meal_plan_item_id") or 999999,
        }
        values.update(overrides)
        return CookLog(**values)

    # --- 1. あとから変える数字 ---

    def test_app_settings_initial_values(self):
        from models import AppSetting

        got = {s.key: s.value for s in self.session.query(AppSetting)}
        self.assertEqual(
            got,
            {
                # 0012(v0.8)で 7 → 14 日(要件定義 v0.8)
                "trial_days": 14,
                "trial_daily_photo_limit": 30,
                "photo_reservation_minutes": 5,
                "recipe_reservation_minutes": 5,
                "notice_popup_max_remaining": 3,
            },
        )

    def test_plan_limits_are_in_plans(self):
        # 1か月の上限は plans に持つ(11/18 の値)。変わったら UPDATE するだけ
        from models import Plan

        got = {p.code: (p.monthly_photo_limit, p.monthly_recipe_limit) for p in self.session.query(Plan)}
        self.assertEqual(got, {"free": (5, 30), "light": (30, 60), "family": (100, 90)})

    # --- 2. 利用回数 ---

    def test_photo_scan_reserve_and_complete(self):
        from sqlalchemy import func

        from models import PhotoScan

        scan = PhotoScan(household_id=self.household.id)
        self.session.add(scan)
        self.session.flush()
        self.session.refresh(scan)
        self.assertEqual(scan.status, "reserved")
        self.assertTrue(scan.is_counted)
        self.assertIsNotNone(scan.scanned_at)

        scan.status = "completed"
        scan.completed_at = func.now()
        self.session.flush()

    def test_reservation_status_and_completed_at_go_together(self):
        from datetime import datetime, timezone

        from models import PhotoScan, SuggestionUse

        now = datetime.now(timezone.utc)
        self.assert_rejected(PhotoScan(household_id=self.household.id, status="done"))
        # completed なのに確定の日時がない/reserved なのに確定の日時がある
        self.assert_rejected(PhotoScan(household_id=self.household.id, status="completed"))
        self.assert_rejected(SuggestionUse(household_id=self.household.id, kind="today", completed_at=now))

    def test_suggestion_use_kind(self):
        from models import SuggestionUse

        for kind in ("today", "three_days"):
            self.session.add(SuggestionUse(household_id=self.household.id, kind=kind))
        self.session.flush()
        self.assert_rejected(SuggestionUse(household_id=self.household.id, kind="weekly"))

    def test_count_completed_this_month(self):
        # 今月の回数 = completed の行の数(reserved は数えない)
        from datetime import datetime, timezone

        from sqlalchemy import func, select

        from models import SuggestionUse

        now = datetime.now(timezone.utc)
        self.session.add_all(
            [
                SuggestionUse(household_id=self.household.id, kind="today", status="completed", completed_at=now),
                SuggestionUse(household_id=self.household.id, kind="three_days", status="completed", completed_at=now),
                SuggestionUse(household_id=self.household.id, kind="today"),
            ]
        )
        self.session.flush()
        count = self.session.scalar(
            select(func.count())
            .select_from(SuggestionUse)
            .where(SuggestionUse.household_id == self.household.id, SuggestionUse.status == "completed")
        )
        self.assertEqual(count, 2)

    def test_usage_notice_once_per_month_and_remaining(self):
        from models import UsageNotice

        self.session.add(UsageNotice(household_id=self.household.id, kind="recipe", year_month="2026-11", remaining=3))
        self.session.flush()
        # 同じ月・同じ回数は1回だけ
        self.assert_rejected(
            UsageNotice(household_id=self.household.id, kind="recipe", year_month="2026-11", remaining=3)
        )
        # ほかの回数・ほかの種類・ほかの月は入る
        self.session.add_all(
            [
                UsageNotice(household_id=self.household.id, kind="recipe", year_month="2026-11", remaining=1),
                UsageNotice(household_id=self.household.id, kind="photo", year_month="2026-11", remaining=3),
                UsageNotice(household_id=self.household.id, kind="recipe", year_month="2026-12", remaining=3),
            ]
        )
        self.session.flush()

    def test_usage_notice_checks(self):
        from models import UsageNotice

        for bad in (
            {"kind": "stripe"},
            {"year_month": "2026-13"},
            {"year_month": "2026/11"},
            {"remaining": -1},
        ):
            values = {"household_id": self.household.id, "kind": "photo", "year_month": "2026-11", "remaining": 1}
            values.update(bad)
            with self.subTest(bad=bad):
                self.assert_rejected(UsageNotice(**values))

    # --- 3. 食事提案の保存 ---

    def test_today_suggestion_with_three_candidates(self):
        plan = self.meal_plan()
        for rank in (1, 2, 3):
            self.session.add(self.item(plan, rank=rank, reason="期限が近い在庫を使えるため"))
        self.session.flush()
        self.session.refresh(plan)
        self.assertEqual([i.rank for i in plan.items], [1, 2, 3])
        self.assertEqual(plan.mode, "normal")
        # 同じ順位の候補は2つ入れない
        self.assert_rejected(self.item(plan, rank=1))

    def test_three_days_plan_slots(self):
        plan = self.meal_plan(kind="three_days", mode="no_fire", status="partial", requested_meals=9, planned_meals=7)
        self.session.add(self.item(plan, rank=None, day=1, meal="breakfast"))
        self.session.add(self.item(plan, rank=None, day=1, meal="lunch"))
        self.session.flush()
        # 同じ日・同じ時間に2つ入れない
        self.assert_rejected(self.item(plan, rank=None, day=1, meal="breakfast"))

    def test_unfilled_slots_keep_reason(self):
        # 組めなかった枠と理由を、提案したときのまま残す(PR #95 ゆり①)
        from models import MealPlanUnfilledSlot

        plan = self.meal_plan(kind="three_days", status="partial", requested_meals=9, planned_meals=7)
        plan.unfilled_slots.append(MealPlanUnfilledSlot(day=3, meal="lunch", reason_code="INSUFFICIENT_STOCK"))
        plan.unfilled_slots.append(MealPlanUnfilledSlot(day=3, meal="dinner", reason_code="INSUFFICIENT_RECIPES"))
        self.session.add(plan)
        self.session.flush()
        self.session.expire_all()
        got = {(s.day, s.meal): s.reason_code for s in plan.unfilled_slots}
        self.assertEqual(got, {(3, "lunch"): "INSUFFICIENT_STOCK", (3, "dinner"): "INSUFFICIENT_RECIPES"})

        for bad in (
            {"day": 3, "meal": "lunch", "reason_code": "INSUFFICIENT_STOCK"},  # 同じ枠は1つだけ
            {"day": 4, "meal": "lunch", "reason_code": "INSUFFICIENT_STOCK"},
            {"day": 1, "meal": "snack", "reason_code": "INSUFFICIENT_STOCK"},
            {"day": 1, "meal": "lunch", "reason_code": "insufficient stock"},  # コードの形ではない
        ):
            with self.subTest(bad=bad):
                self.assert_rejected(MealPlanUnfilledSlot(meal_plan_id=plan.id, **bad))

        # 提案を消したら、組めなかった枠も消える
        plan_id = plan.id
        self.session.delete(plan)
        self.session.flush()
        self.assertEqual(self.session.query(MealPlanUnfilledSlot).filter_by(meal_plan_id=plan_id).count(), 0)

    def test_meal_plan_item_needs_rank_or_slot(self):
        plan = self.meal_plan()
        self.session.add(plan)
        self.session.flush()
        for bad in (
            {"rank": None},  # どちらもない
            {"day": 1, "meal": "lunch"},  # 両方ある
            {"rank": None, "day": 1},  # 日だけ(朝昼晩がない)
            {"rank": 4},
            {"rank": None, "day": 4, "meal": "lunch"},
            {"rank": None, "day": 1, "meal": "snack"},
            {"servings": Decimal("0")},
        ):
            with self.subTest(bad=bad):
                self.assert_rejected(self.item(plan, **bad))

    def test_meal_plan_checks(self):
        for bad in (
            {"kind": "weekly"},
            {"mode": "camping"},
            {"status": "validation_failed"},  # 返せなかった提案は保存しない
            {"planned_meals": 10},
            {"requested_meals": 7, "planned_meals": 8},
            {"cooking_water_ml": -1},
        ):
            with self.subTest(bad=bad):
                self.assert_rejected(self.meal_plan(**bad))

    def test_alternative_and_stock_use_snapshot(self):
        from models import MealPlanAlternative, MealPlanStockUse

        stock = self.stock()
        plan = self.meal_plan()
        item = self.item(plan)
        item.alternatives.append(
            MealPlanAlternative(recipe_id=self.recipe.id, servings=Decimal("1.0"), display_reason="カレーが苦手な人はこちら")
        )
        self.session.add_all([stock, plan])
        self.session.flush()
        use = MealPlanStockUse(
            meal_plan_item_id=item.id,
            stock_item_id=stock.id,
            stock_version=stock.version,
            quantity=1,
            stock_name=stock.name,
            expires_on=stock.expires_on,
            expiry_precision="month",
            unit_id=stock.unit_id,
        )
        self.session.add(use)
        self.session.flush()
        self.session.refresh(use)
        self.assertEqual(use.calculation_status, "verified")

        # 在庫を消しても、提案したときの名前・期限は残る(stock_item_id だけ NULL)
        self.session.delete(stock)
        self.session.flush()
        self.session.refresh(use)
        self.assertIsNone(use.stock_item_id)
        self.assertEqual(use.stock_name, "さば缶")
        self.assertEqual(use.expires_on, date(2027, 7, 31))

    def test_stock_use_unknown_is_not_zero(self):
        from models import MealPlanStockUse

        plan = self.meal_plan()
        item = self.item(plan)
        self.session.add(plan)
        self.session.flush()
        # 計算できないときは個数を NULL にする(0 にしない)
        ok = MealPlanStockUse(meal_plan_item_id=item.id, calculation_status="unknown", stock_name="米")
        self.session.add(ok)
        self.session.flush()
        for bad in (
            {"calculation_status": "unknown", "quantity": 1},
            {"quantity": 0},
            {"calculation_status": "guess"},
            {"expiry_precision": "year"},
            {"stock_version": 0},
        ):
            with self.subTest(bad=bad):
                self.assert_rejected(MealPlanStockUse(meal_plan_item_id=item.id, stock_name="さば缶", **bad))

    def test_deleting_plan_deletes_items_but_keeps_cook_log(self):
        from models import CookLog, MealPlanAlternative, MealPlanItem, MealPlanStockUse

        plan = self.meal_plan()
        item = self.item(plan)
        item.alternatives.append(
            MealPlanAlternative(recipe_id=self.recipe.id, servings=Decimal("1.0"), display_reason="代わり")
        )
        item.stock_uses.append(MealPlanStockUse(quantity=1, stock_name="さば缶"))
        self.session.add(plan)
        self.session.flush()
        log = self.cook_log(meal_plan_item_id=item.id)
        self.session.add(log)
        self.session.flush()
        item_id, log_id = item.id, log.id

        self.session.delete(plan)
        self.session.flush()
        self.session.expire_all()
        self.assertIsNone(self.session.get(MealPlanItem, item_id))
        self.assertEqual(self.session.query(MealPlanAlternative).filter_by(meal_plan_item_id=item_id).count(), 0)
        self.assertEqual(self.session.query(MealPlanStockUse).filter_by(meal_plan_item_id=item_id).count(), 0)
        # 提案が消えても「作った」の記録は残り、人数と1回目の suggestion_id も分かる(PR #95 ゆり②)
        log = self.session.get(CookLog, log_id)
        self.assertIsNone(log.meal_plan_item_id)
        self.assertEqual(log.suggestion_id, item_id)
        self.assertEqual(log.servings, Decimal("2.8"))

    def test_suggestion_id_must_match_item(self):
        plan = self.meal_plan()
        item = self.item(plan)
        self.session.add(plan)
        self.session.flush()
        # 提案につないでいるときに、ちがう suggestion_id は入れられない
        self.assert_rejected(self.cook_log(meal_plan_item_id=item.id, suggestion_id=item.id + 1))
        self.assert_rejected(self.cook_log(suggestion_id=None))

    def test_recipe_used_by_plan_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        plan = self.meal_plan()
        self.session.add(self.item(plan))
        self.session.flush()
        savepoint = self.session.begin_nested()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM recipes WHERE id = :id"), {"id": self.recipe.id})
        savepoint.rollback()

    # --- 4. 「作った」の記録 ---

    def test_same_idempotency_key_only_once_per_household(self):
        from models import Household

        self.session.add(self.cook_log())
        self.session.flush()
        self.assert_rejected(self.cook_log())
        # ほかの家庭なら同じキーでも入る
        other = Household()
        self.session.add(other)
        self.session.flush()
        self.session.add(self.cook_log(household_id=other.id))
        self.session.flush()

    def test_cook_log_checks(self):
        for bad in ({"status": "cancelled"}, {"servings": Decimal("0")}):
            with self.subTest(bad=bad):
                self.assert_rejected(self.cook_log(**bad))

    def test_cook_log_items_keep_deleted_stock_id(self):
        from models import CookLogItem, Unit

        stock = self.stock()
        self.session.add(stock)
        self.session.flush()
        log = self.cook_log()
        # 2缶しかないのに3缶使った → 2缶減らして0、1缶足りない
        log.items.append(
            CookLogItem(
                stock_item_id=stock.id,
                requested_quantity=3,
                deducted_quantity=2,
                shortage_quantity=1,
                quantity_after=0,
                version_after=2,
                unit_id=self.master_id(Unit, "can"),
                reason_code="INSUFFICIENT_STOCK",
            )
        )
        self.session.add(log)
        self.session.flush()
        stock_id = stock.id

        # 在庫を消しても、記録の在庫 ID は残る(外部キーにしていない)
        self.session.delete(stock)
        self.session.flush()
        self.session.expire_all()
        self.assertEqual(log.items[0].stock_item_id, stock_id)
        self.assertEqual(log.items[0].shortage_quantity, 1)

    def test_cook_log_item_checks(self):
        from models import CookLogItem

        log = self.cook_log()
        self.session.add(log)
        self.session.flush()
        # 大袋:個数はなく、使ったあとの残量だけ
        self.session.add(CookLogItem(cook_log_id=log.id, stock_item_id=1, remaining_level_after="half", version_after=4))
        # 計算できなかった:足りない数は NULL と理由
        self.session.add(CookLogItem(cook_log_id=log.id, stock_item_id=2, reason_code="CALCULATION_UNKNOWN"))
        self.session.flush()
        for bad in (
            {"requested_quantity": 3, "deducted_quantity": 2, "shortage_quantity": 0},  # 合わない
            {"shortage_quantity": 1},  # 足りないのに理由がない
            {"quantity_after": -1},  # マイナスにしない
            {"deducted_quantity": -1},
            {"version_after": 0},
            {"remaining_level_after": "full_bag"},
            {"reason_code": "OUT_OF_STOCK"},
        ):
            with self.subTest(bad=bad):
                self.assert_rejected(CookLogItem(cook_log_id=log.id, **bad))

    def test_deleting_household_deletes_everything(self):
        from sqlalchemy import text

        from models import PhotoScan, SuggestionUse, UsageNotice

        plan = self.meal_plan()
        self.session.add(self.item(plan))
        self.session.add_all(
            [
                PhotoScan(household_id=self.household.id),
                SuggestionUse(household_id=self.household.id, kind="today"),
                UsageNotice(household_id=self.household.id, kind="photo", year_month="2026-11", remaining=1),
                self.cook_log(),
            ]
        )
        self.session.flush()
        self.session.execute(text("DELETE FROM households WHERE id = :id"), {"id": self.household.id})
        for table in ("photo_scans", "suggestion_uses", "usage_notices", "meal_plans", "cook_logs"):
            with self.subTest(table=table):
                count = self.session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE household_id = :id"), {"id": self.household.id}
                )
                self.assertEqual(count, 0)

    # --- マイグレーションの行き来 ---

    def test_downgrade_to_0005_and_upgrade_again(self):
        from sqlalchemy import inspect

        self.session.close()
        try:
            self.command.downgrade(self.config, "0005")
            names = set(inspect(self.engine).get_table_names())
            self.assertFalse(NEW_TABLES & names)
            # 0005 までの表は残る
            self.assertTrue({"shopping_lists", "recipes", "stock_items", "plans"} <= names)
        finally:
            self.command.upgrade(self.config, "head")
        self.assertTrue(NEW_TABLES <= set(inspect(self.engine).get_table_names()))
        self.setUp()


if __name__ == "__main__":
    unittest.main()
