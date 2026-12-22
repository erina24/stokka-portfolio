"""マイグレーション 0012(DB設計 v0.8)のテスト。

1. stripe_webhook_events(Stripe の通知の記録)
2. レシピの作り方に「電子レンジ」
3. お試しの日数 14 日
4. 買い物リストの理由を複数・分類の確認が必要な在庫
5. ライトの値段 300 円
TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StripeEventsAndMoreMigrationTests(unittest.TestCase):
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

        from models import Household

        self.session = Session(self.engine)
        self.household = Household()
        self.session.add(self.household)
        self.session.flush()

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    # --- 手伝い ---

    def assert_rejected(self, obj, error=None):
        """保存できないことを確かめる。セーブポイントで戻すので、前に入れた行は残る。"""
        from sqlalchemy.exc import IntegrityError

        savepoint = self.session.begin_nested()
        self.session.add(obj)
        with self.assertRaises(error or IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def event(self, **overrides):
        from models import StripeWebhookEvent

        values = {"stripe_event_id": "evt_test_001", "event_type": "checkout.session.completed"}
        values.update(overrides)
        return StripeWebhookEvent(**values)

    def recipe(self, **overrides):
        from models import Recipe

        values = {
            "code": "test_microwave",
            "name": "レンジでおかゆ",
            "servings": 1,
            "cook_minutes": 5,
            "steps": ["器に入れる", "レンジで温める"],
            "cooking_method": "電子レンジ",
            "uses_fire": False,
            "uses_microwave": True,
            "uses_cooking_water": False,
            "has_staple": True,
            "has_protein": False,
            "has_vegetable": False,
        }
        values.update(overrides)
        return Recipe(**values)

    def shopping_list(self, **overrides):
        from models import ShoppingList

        values = {"household_id": self.household.id, "days": 3, "member_count": 2,
                  "total_portion": Decimal("2.0")}
        values.update(overrides)
        return ShoppingList(**values)

    def item(self, **overrides):
        from models import ShoppingListItem

        values = {"stockpile_group_code": "staple", "amount_unit": "meal", "required_amount": 18,
                  "stock_amount": None, "shortage_amount": None,
                  "stock_unknown_reasons": ["bulk_remaining", "no_content_amount"]}
        values.update(overrides)
        return ShoppingListItem(**values)

    # --- 1. Stripe の通知の記録 ---

    def test_stripe_event_table(self):
        from sqlalchemy import inspect

        inspector = inspect(self.engine)
        self.assertEqual(
            {c["name"] for c in inspector.get_columns("stripe_webhook_events")},
            {"id", "stripe_event_id", "event_type", "received_at", "processed_at", "created_at", "updated_at"},
        )
        uniques = {u["name"] for u in inspector.get_unique_constraints("stripe_webhook_events")}
        self.assertIn("uq_stripe_webhook_events_stripe_event_id", uniques)

    def test_save_event_then_mark_processed(self):
        from sqlalchemy import func

        event = self.event()
        self.session.add(event)
        self.session.flush()
        self.session.refresh(event)
        # 受けとった日時は自動で入り、処理が終わるまで processed_at は NULL
        self.assertIsNotNone(event.received_at)
        self.assertIsNone(event.processed_at)
        event.processed_at = func.now()
        self.session.flush()
        self.session.refresh(event)
        self.assertIsNotNone(event.processed_at)

    def test_same_event_only_once(self):
        # Stripe が同じ通知を2回送っても、2行目は入らない(2回処理しない)
        self.session.add(self.event())
        self.session.flush()
        self.assert_rejected(self.event(event_type="checkout.session.completed"))
        self.session.add(self.event(stripe_event_id="evt_test_002"))
        self.session.flush()

    def test_event_rules(self):
        from sqlalchemy.exc import DataError

        for case in ({"stripe_event_id": ""}, {"event_type": ""}, {"stripe_event_id": None},
                     {"event_type": None}):
            with self.subTest(case=case):
                self.assert_rejected(self.event(**case))
        self.assert_rejected(self.event(event_type="a" * 101), DataError)

    def test_event_kept_when_household_deleted(self):
        # 家庭とはつながないので、家庭を消しても通知の記録は残る
        from sqlalchemy import delete, func, select

        from models import Household, StripeWebhookEvent

        self.session.add(self.event())
        self.session.flush()
        self.session.execute(delete(Household).where(Household.id == self.household.id))
        self.assertEqual(self.session.scalar(select(func.count()).select_from(StripeWebhookEvent)), 1)

    # --- 2. 電子レンジ ---

    def test_microwave_cooking_method(self):
        self.session.add(self.recipe())
        self.session.flush()
        # 今までの4つも入る・ほかの値は入らない
        for i, method in enumerate(("非加熱", "湯せん", "湯沸かし・茹でる・煮る", "炒める")):
            self.session.add(self.recipe(code=f"test_old_{i}", cooking_method=method, uses_microwave=False))
        self.session.flush()
        self.assert_rejected(self.recipe(code="test_bad", cooking_method="レンジ"))

    # --- 3. お試しの日数 ---

    def test_trial_days_is_14(self):
        from models import AppSetting

        self.assertEqual(self.session.get(AppSetting, "trial_days").value, 14)

    # --- 5. ライトの値段 ---

    def test_light_price_is_300(self):
        from models import Plan

        self.assertEqual(self.session.get(Plan, "light").monthly_price_yen, 300)

    # --- 4. 買い物リスト ---

    def test_unknown_reasons_can_be_many(self):
        shopping = self.shopping_list()
        shopping.items = [
            self.item(),
            self.item(stockpile_group_code="water", amount_unit="ml", required_amount=18000,
                      stock_amount=6000, shortage_amount=12000, stock_unknown_reasons=[]),
        ]
        self.session.add(shopping)
        self.session.flush()
        self.session.expire_all()
        self.session.refresh(shopping)
        got = {i.stockpile_group_code: i.stock_unknown_reasons for i in shopping.items}
        self.assertEqual(got, {"staple": ["bulk_remaining", "no_content_amount"], "water": []})

    def test_reasons_default_to_empty(self):
        # 在庫がわかるときは、理由を書かなくても空の配列になる
        from models import ShoppingListItem

        shopping = self.shopping_list()
        shopping.items = [ShoppingListItem(stockpile_group_code="staple", amount_unit="meal", required_amount=18,
                                           stock_amount=10, shortage_amount=8)]
        self.session.add(shopping)
        self.session.flush()
        self.session.expire_all()
        self.session.refresh(shopping)
        self.assertEqual(shopping.items[0].stock_unknown_reasons, [])

    def test_unknown_reasons_rules(self):
        shopping = self.shopping_list()
        self.session.add(shopping)
        self.session.flush()
        cases = [
            {"stock_unknown_reasons": []},  # 在庫がわからないのに理由がない
            {"stock_amount": 10, "shortage_amount": 8},  # 在庫がわかるのに理由がある
            {"stock_unknown_reasons": ["bulk_remaining", None]},  # NULL の理由
            {"stock_unknown_reasons": [""]},  # 空の理由
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assert_rejected(self.item(shopping_list_id=shopping.id, **case))

    def stock(self, name="さば缶", household=None):
        from datetime import date

        from sqlalchemy import select

        from models import Category, StockItem, Unit

        return StockItem(
            household_id=(household or self.household).id, name=name,
            category_id=self.session.scalar(select(Category.id).where(Category.code == "fish")),
            quantity_type="count", quantity=1,
            unit_id=self.session.scalar(select(Unit.id).where(Unit.code == "can")),
            expires_on=date(2027, 7, 31),
        )

    def test_unclassified_stocks_saved_and_shown_again(self):
        # 小分類が入っていない在庫を保存し、もう一度開いたときも、どの在庫かを出せる
        from models import ShoppingListUnclassifiedStock

        a, b = self.stock("なにかの缶"), self.stock("もらった缶")
        self.session.add_all([a, b])
        self.session.flush()
        shopping = self.shopping_list()
        shopping.unclassified_stocks = [ShoppingListUnclassifiedStock(stock_item_id=b.id),
                                        ShoppingListUnclassifiedStock(stock_item_id=a.id)]
        self.session.add(shopping)
        self.session.flush()
        self.session.expire_all()
        self.session.refresh(shopping)
        self.assertEqual([u.stock_item_id for u in shopping.unclassified_stocks], sorted([a.id, b.id]))

    def test_unclassified_stock_once_per_list(self):
        from models import ShoppingListUnclassifiedStock

        stock, shopping = self.stock(), self.shopping_list()
        self.session.add_all([stock, shopping])
        self.session.flush()
        self.session.add(ShoppingListUnclassifiedStock(shopping_list_id=shopping.id, stock_item_id=stock.id))
        self.session.flush()
        self.assert_rejected(ShoppingListUnclassifiedStock(shopping_list_id=shopping.id, stock_item_id=stock.id))
        self.assert_rejected(ShoppingListUnclassifiedStock(shopping_list_id=shopping.id, stock_item_id=999999999))

    def test_deleting_stock_or_list_removes_unclassified_rows(self):
        from sqlalchemy import delete, func, select

        from models import ShoppingList, ShoppingListUnclassifiedStock, StockItem

        def count():
            return self.session.scalar(select(func.count()).select_from(ShoppingListUnclassifiedStock))

        a, b = self.stock("なにかの缶"), self.stock("もらった缶")
        shopping = self.shopping_list()
        self.session.add_all([a, b, shopping])
        self.session.flush()
        self.session.add_all([ShoppingListUnclassifiedStock(shopping_list_id=shopping.id, stock_item_id=a.id),
                              ShoppingListUnclassifiedStock(shopping_list_id=shopping.id, stock_item_id=b.id)])
        self.session.flush()
        # 在庫を消すと、その行だけ消える(消えた在庫は出さない)
        self.session.execute(delete(StockItem).where(StockItem.id == a.id))
        self.assertEqual(count(), 1)
        # 買い物リストを消すと、のこりも消える(在庫は残る)
        self.session.execute(delete(ShoppingList).where(ShoppingList.id == shopping.id))
        self.assertEqual(count(), 0)
        self.assertIsNotNone(self.session.scalar(select(StockItem.id).where(StockItem.id == b.id)))

    def test_unclassified_index_exists(self):
        from sqlalchemy import inspect

        indexes = {i["name"] for i in inspect(self.engine).get_indexes("shopping_list_unclassified_stocks")}
        self.assertIn("ix_shopping_list_unclassified_stocks_stock_item_id", indexes)

    # --- もどす ---

    def test_downgrade_to_0011_and_upgrade_again(self):
        from sqlalchemy import inspect, text

        def columns(table):
            return {c["name"] for c in inspect(self.engine).get_columns(table)}

        # 理由が2つある行を入れておく(downgrade で最初の1つが残る)
        shopping = self.shopping_list()
        shopping.items = [self.item()]
        self.session.add(shopping)
        self.session.flush()
        list_id, household_id = shopping.id, self.household.id
        self.session.commit()
        self.session.close()
        try:
            self.command.downgrade(self.config, "0011")
            self.assertNotIn("stripe_webhook_events", inspect(self.engine).get_table_names())
            self.assertIn("stock_unknown_reason", columns("shopping_list_items"))
            self.assertNotIn("shopping_list_unclassified_stocks", inspect(self.engine).get_table_names())
            with self.engine.connect() as conn:
                reason = conn.scalar(text(
                    "SELECT stock_unknown_reason FROM shopping_list_items WHERE shopping_list_id = :id"
                ), {"id": list_id})
                trial = conn.scalar(text("SELECT value FROM app_settings WHERE key = 'trial_days'"))
            self.assertEqual(reason, "bulk_remaining")
            self.assertEqual(trial, 7)
            with self.engine.connect() as conn:
                price = conn.scalar(text("SELECT monthly_price_yen FROM plans WHERE code = 'light'"))
            self.assertEqual(price, 100)
        finally:
            self.command.upgrade(self.config, "head")
        self.assertIn("stock_unknown_reasons", columns("shopping_list_items"))
        with self.engine.begin() as conn:
            reasons = conn.scalar(text(
                "SELECT stock_unknown_reasons FROM shopping_list_items WHERE shopping_list_id = :id"
            ), {"id": list_id})
            self.assertEqual(reasons, ["bulk_remaining"])
            conn.execute(text("DELETE FROM shopping_lists WHERE id = :id"), {"id": list_id})
            conn.execute(text("DELETE FROM households WHERE id = :id"), {"id": household_id})
        self.setUp()

    def test_downgrade_stops_when_microwave_recipe_exists(self):
        from sqlalchemy import text

        self.session.add(self.recipe(code="test_microwave_downgrade"))
        household_id = self.household.id
        self.session.commit()
        self.session.close()
        try:
            with self.assertRaises(RuntimeError):
                self.command.downgrade(self.config, "0011")
        finally:
            with self.engine.begin() as conn:
                conn.execute(text("DELETE FROM recipes WHERE code = 'test_microwave_downgrade'"))
                conn.execute(text("DELETE FROM households WHERE id = :id"), {"id": household_id})
            self.command.upgrade(self.config, "head")
        self.setUp()


if __name__ == "__main__":
    unittest.main()
