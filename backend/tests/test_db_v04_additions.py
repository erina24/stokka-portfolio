"""マイグレーション 0005(DB設計 v0.4)のテスト。

分類の追加(冷蔵品・冷凍野菜)・在庫が 0 のときの期限・買い物リスト・プランの値段・
レシピの注意書き・苦手な物の候補のグループ。
test_db_stock_items.py と同じく、TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

SHOPPING_TABLES = {"age_groups", "stockpile_groups", "shopping_lists", "shopping_list_items", "food_tag_groups"}


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class V04AdditionsMigrationTests(unittest.TestCase):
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

    def master_id(self, model, code):
        from sqlalchemy import select

        return self.session.scalar(select(model.id).where(model.code == code))

    def stock(self, **overrides):
        """数で管理する在庫(さば缶 2缶・期限あり)。overrides で項目を変える。"""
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

    def no_expiry(self):
        # expiry_precision・expiry_type には DB のデフォルトがあるので、None ではなく null() で NULL を入れる
        # (None だと INSERT から外れて 'day'・'best_before' が入る。stock_service.py の expiry_type と同じ書き方)
        from sqlalchemy import null

        return {"expires_on": None, "expiry_precision": null(), "expiry_type": null()}

    def bulk(self, **overrides):
        """大袋の在庫(米)。"""
        from models import Category

        values = {
            "name": "米",
            "category_id": self.master_id(Category, "staple"),
            "quantity_type": "bulk",
            "quantity": None,
            "unit_id": None,
            "remaining_level": "full",
        }
        values.update(overrides)
        return self.stock(**values)

    def assert_rejected(self, obj):
        """保存できないことを確かめる。セーブポイントで戻すので、前に入れた行は残る。"""
        from sqlalchemy.exc import IntegrityError

        savepoint = self.session.begin_nested()
        self.session.add(obj)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def shopping_list(self, days=3, **overrides):
        from models import ShoppingList

        values = {"household_id": self.household.id, "days": days, "member_count": 3, "total_portion": Decimal("2.8")}
        values.update(overrides)
        return ShoppingList(**values)

    # --- 1. 分類 ---

    def test_new_categories(self):
        from models import Category, Subcategory

        rows = (
            self.session.query(Subcategory.code, Category.code, Subcategory.name)
            .join(Category, Subcategory.category_id == Category.id)
            .all()
        )
        got = {code: (major, name) for code, major, name in rows}
        self.assertEqual(len(got), 40)
        self.assertEqual(got["frozen_vegetables"], ("vegetable", "冷凍野菜"))
        self.assertEqual(got["eggs"], ("chilled", "卵"))
        self.assertEqual(got["tofu_and_natto"], ("chilled", "豆腐・納豆"))
        self.assertEqual(got["dairy_products"], ("chilled", "乳製品"))
        chilled = self.session.query(Category).filter_by(code="chilled").one()
        self.assertEqual(chilled.name, "冷蔵品")

    def test_subcategory_sort_order_is_grouped(self):
        from models import Subcategory

        codes = [s.code for s in self.session.query(Subcategory).order_by(Subcategory.sort_order)]
        self.assertEqual(len(set(s.sort_order for s in self.session.query(Subcategory))), 40)
        self.assertEqual(codes.index("frozen_vegetables"), codes.index("shelf_stable_vegetables") + 1)
        self.assertEqual(codes[codes.index("tea_and_drinks") + 1 : codes.index("tea_and_drinks") + 4],
                         ["eggs", "tofu_and_natto", "dairy_products"])

    def test_stock_can_use_new_subcategory(self):
        from models import Category, StorageLocation, Subcategory, Unit

        item = self.stock(
            name="卵",
            category_id=self.master_id(Category, "chilled"),
            subcategory_id=self.master_id(Subcategory, "eggs"),
            unit_id=self.master_id(Unit, "pack"),
            storage_location_id=self.master_id(StorageLocation, "fridge"),
            expiry_type="use_by",
        )
        self.session.add(item)
        self.session.flush()
        self.assertIsNotNone(item.id)

    # --- 2. 在庫が 0 のときの期限 ---

    def test_zero_quantity_without_expiry_is_allowed(self):
        item = self.stock(quantity=0, **self.no_expiry())
        self.session.add(item)
        self.session.flush()
        self.session.refresh(item)
        self.assertIsNone(item.expires_on)
        self.assertIsNone(item.expiry_precision)
        self.assertIsNone(item.expiry_type)

    def test_empty_bulk_without_expiry_is_allowed(self):
        # お米などの大袋を「なくなった」で登録する(買い物リストに出すため)
        from models import Subcategory

        item = self.bulk(remaining_level="empty", subcategory_id=self.master_id(Subcategory, "rice"), **self.no_expiry())
        self.session.add(item)
        self.session.flush()
        self.assertIsNotNone(item.id)

    def test_zero_quantity_can_still_have_expiry(self):
        self.session.add(self.stock(quantity=0))
        self.session.add(self.bulk(remaining_level="empty"))
        self.session.flush()

    def test_in_stock_requires_expiry(self):
        self.assert_rejected(self.stock(quantity=1, **self.no_expiry()))
        for level in ("full", "half", "low"):
            with self.subTest(level=level):
                self.assert_rejected(self.bulk(remaining_level=level, **self.no_expiry()))

    def test_none_uses_db_default(self):
        # None のままだと DB のデフォルト('day')が入り、日付がないので保存できない(まちがいに気づける)
        self.assert_rejected(self.stock(quantity=0, expires_on=None, expiry_precision=None, expiry_type=None))

    def test_expiry_pair(self):
        # 日付がないのに「日まで」、日付があるのに精度がない、はだめ
        from sqlalchemy import null

        self.assert_rejected(self.stock(quantity=0, expires_on=None, expiry_precision="day", expiry_type=null()))
        self.assert_rejected(self.stock(quantity=0, expiry_precision=null()))

    def test_expiry_type_needs_date(self):
        from sqlalchemy import null

        self.assert_rejected(self.stock(quantity=0, expires_on=None, expiry_precision=null(), expiry_type="best_before"))

    def test_quantity_becomes_zero_keeps_expiry(self):
        item = self.stock()
        self.session.add(item)
        self.session.flush()
        item.quantity = 0
        self.session.flush()
        self.session.refresh(item)
        self.assertEqual(item.expires_on, date(2027, 7, 31))

    def test_restock_needs_expiry(self):
        # 期限なしの 0 個に数を入れるときは、期限も入れないと保存できない
        from sqlalchemy.exc import IntegrityError

        item = self.stock(quantity=0, **self.no_expiry())
        self.session.add(item)
        self.session.flush()
        savepoint = self.session.begin_nested()
        item.quantity = 3
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def test_no_expiry_sorts_last(self):
        # 在庫一覧の「期限が近い順」(ORDER BY expires_on)では、期限なしはいちばん下に来る
        from sqlalchemy import select

        from models import StockItem

        self.session.add_all([self.stock(name="期限なし", quantity=0, **self.no_expiry()), self.stock(name="期限あり")])
        self.session.flush()
        names = self.session.scalars(
            select(StockItem.name).where(StockItem.household_id == self.household.id).order_by(StockItem.expires_on)
        ).all()
        self.assertEqual(names, ["期限あり", "期限なし"])

    # --- 3. 買い物リスト ---

    def test_age_groups_initial_data(self):
        from models import AgeGroup

        got = {g.code: g.portion for g in self.session.query(AgeGroup)}
        self.assertEqual(
            got,
            {"adult": Decimal("1.0"), "elementary": Decimal("0.8"), "preschool": Decimal("0.8"), "infant": Decimal("0.0")},
        )

    def test_stockpile_groups_initial_data(self):
        from models import StockpileGroup

        got = {
            g.code: (g.daily_amount, g.amount_unit, g.uses_age_portion)
            for g in self.session.query(StockpileGroup).order_by(StockpileGroup.sort_order)
        }
        self.assertEqual(list(got), ["water", "staple", "main_dish", "side_dish", "ready_to_eat"])
        self.assertEqual(got["water"], (Decimal("3000.0"), "ml", False))
        self.assertEqual(got["staple"], (Decimal("3.0"), "meal", True))
        self.assertEqual(got["main_dish"], (Decimal("3.0"), "meal", True))
        self.assertEqual(got["side_dish"], (Decimal("2.0"), "meal", True))
        self.assertEqual(got["ready_to_eat"], (Decimal("1.0"), "times", True))

    def test_subcategory_groups(self):
        from models import Subcategory

        group_of = {s.code: s.stockpile_group_code for s in self.session.query(Subcategory)}
        self.assertEqual(group_of["drinking_water"], "water")
        self.assertEqual(group_of["packaged_rice"], "staple")
        self.assertEqual(group_of["canned_fish_in_oil"], "main_dish")
        self.assertEqual(group_of["frozen_vegetables"], "side_dish")
        self.assertEqual(group_of["snacks"], "ready_to_eat")
        # お茶は水のめやすに入れない・ミルクは在庫の数だけ出す・ルゥは1食にならない
        for code in ("tea_and_drinks", "infant_formula", "baby_food", "roux"):
            self.assertIsNone(group_of[code], code)
        # 水のグループは水だけ
        self.assertEqual([c for c, g in group_of.items() if g == "water"], ["drinking_water"])

    def test_save_shopping_list(self):
        from models import ShoppingListItem

        shopping = self.shopping_list()
        shopping.items = [
            ShoppingListItem(stockpile_group_code="water", amount_unit="ml",
                             required_amount=27000, stock_amount=12000, shortage_amount=15000),
            ShoppingListItem(stockpile_group_code="staple", amount_unit="meal",
                             required_amount=26, stock_amount=None, shortage_amount=None,
                             stock_unknown_reasons=["bulk_remaining"]),
            # integer(約21億)をこえる量も入る(bigint)
            ShoppingListItem(stockpile_group_code="main_dish", amount_unit="meal",
                             required_amount=3_000_000_000, stock_amount=0, shortage_amount=3_000_000_000),
        ]
        self.session.add(shopping)
        self.session.flush()
        self.session.expire_all()
        self.session.refresh(shopping)
        self.assertIsNotNone(shopping.calculated_at)
        self.assertEqual([i.stockpile_group_code for i in shopping.items], ["main_dish", "staple", "water"])
        self.assertEqual(shopping.items[0].required_amount, 3_000_000_000)
        self.assertEqual(shopping.items[1].stock_unknown_reasons, ["bulk_remaining"])

    def test_one_list_per_household_and_days(self):
        self.session.add(self.shopping_list(days=3))
        self.session.add(self.shopping_list(days=7))
        self.session.flush()
        self.assert_rejected(self.shopping_list(days=3))

    def test_recalculate_replaces_items(self):
        from models import ShoppingListItem

        shopping = self.shopping_list()
        shopping.items = [ShoppingListItem(stockpile_group_code="water", amount_unit="ml", required_amount=27000,
                                           stock_unknown_reasons=["no_content_amount"])]
        self.session.add(shopping)
        self.session.flush()
        # 再計算:中身を入れかえて、計算した日時を新しくする
        shopping.items = [ShoppingListItem(stockpile_group_code="water", amount_unit="ml", required_amount=36000,
                                           stock_amount=0, shortage_amount=36000,
                                           # 同じグループを入れかえると UPDATE になるので、理由の空の配列も書く
                                           stock_unknown_reasons=[])]
        shopping.member_count = 4
        self.session.flush()
        self.session.expire_all()
        self.assertEqual([i.required_amount for i in shopping.items], [36000])

    def test_shopping_list_rules(self):
        from models import ShoppingListItem

        self.assert_rejected(self.shopping_list(days=5))
        self.assert_rejected(self.shopping_list(member_count=-1))
        shopping = self.shopping_list()
        self.session.add(shopping)
        self.session.flush()
        cases = [
            {"amount_unit": "kg"},
            {"required_amount": -1},
            {"stock_amount": -1},
            {"shortage_amount": -1, "stock_amount": 0},
            {"stock_amount": None, "shortage_amount": 0,  # 在庫がわからないのに「足りない量 0」にはしない
             "stock_unknown_reasons": ["no_content_amount"]},
            {"stock_amount": None, "shortage_amount": None},  # わからない理由がない
            {"stock_amount": None, "shortage_amount": None, "stock_unknown_reasons": []},  # 理由が空
            {"stock_unknown_reasons": ["no_content_amount"]},  # 在庫がわかるのに理由がある
            {"stockpile_group_code": "unknown"},
        ]
        for case in cases:
            values = {"shopping_list_id": shopping.id, "stockpile_group_code": "water", "amount_unit": "ml",
                      "required_amount": 100, "stock_amount": 50, "shortage_amount": 50}
            values.update(case)
            with self.subTest(case=case):
                self.assert_rejected(ShoppingListItem(**values))

    def test_deleting_household_deletes_shopping_lists(self):
        from sqlalchemy import func, select

        from models import Household, ShoppingListItem

        shopping = self.shopping_list()
        shopping.items = [ShoppingListItem(stockpile_group_code="water", amount_unit="ml", required_amount=1,
                                           stock_unknown_reasons=["no_content_amount"])]
        self.session.add(shopping)
        self.session.flush()
        list_id = shopping.id
        self.session.expire_all()
        self.session.delete(self.session.get(Household, self.household.id))
        self.session.flush()
        left = self.session.scalar(
            select(func.count()).select_from(ShoppingListItem).where(ShoppingListItem.shopping_list_id == list_id)
        )
        self.assertEqual(left, 0)

    def test_group_in_use_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM stockpile_groups WHERE code = 'water'"))

    def test_foreign_key_indexes(self):
        from sqlalchemy import inspect

        inspector = inspect(self.engine)
        sub = {tuple(ix["column_names"]) for ix in inspector.get_indexes("subcategories")}
        self.assertIn(("stockpile_group_code",), sub)
        items = {tuple(ix["column_names"]) for ix in inspector.get_indexes("shopping_list_items")}
        self.assertIn(("stockpile_group_code",), items)
        tags = {tuple(ix["column_names"]) for ix in inspector.get_indexes("food_tags")}
        self.assertIn(("group_code",), tags)

    # --- 4. プランの値段 ---

    def test_plan_prices(self):
        from models import Plan

        prices = {p.code: p.monthly_price_yen for p in self.session.query(Plan)}
        # ライトは 0012(v0.8)で 100 → 300 円(ひとみさん #123)、ファミリーは 0013(v0.9)で 200 → 500 円
        self.assertEqual(prices, {"free": 0, "light": 300, "family": 500})

    def test_stripe_price_id_is_unique(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        self.session.execute(text("UPDATE plans SET stripe_price_id = 'price_test_1' WHERE code = 'light'"))
        savepoint = self.session.begin_nested()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("UPDATE plans SET stripe_price_id = 'price_test_1' WHERE code = 'family'"))
        savepoint.rollback()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("UPDATE plans SET monthly_price_yen = -1 WHERE code = 'light'"))

    # --- 5. レシピの注意書き ---

    def test_recipe_note(self):
        from models import Recipe

        values = {
            "code": "R017", "name": "さば缶のせごはん", "servings": 1, "cook_minutes": 5, "steps": ["のせる"],
            "cooking_method": "非加熱", "uses_fire": False, "uses_cooking_water": False,
            "has_staple": True, "has_protein": True, "has_vegetable": False,
        }
        with_note = Recipe(**values, note="温めずに食べられる商品だけ")
        without_note = Recipe(**{**values, "code": "R018"})
        self.session.add_all([with_note, without_note])
        self.session.flush()
        self.session.refresh(with_note)
        self.session.refresh(without_note)
        self.assertEqual(with_note.note, "温めずに食べられる商品だけ")
        self.assertIsNone(without_note.note)

    # --- 6. 苦手な物の候補のグループ ---

    def test_food_tag_groups_initial_data(self):
        from models import FoodTagGroup

        got = [(g.code, g.name) for g in self.session.query(FoodTagGroup).order_by(FoodTagGroup.sort_order)]
        self.assertEqual(
            got,
            [
                ("vegetables_mushrooms", "野菜・きのこ"),
                ("fish_meat", "魚・肉"),
                ("egg_dairy_soy", "卵・乳・大豆"),
                ("fruit_nuts", "果物・ナッツ"),
                ("snacks_other", "おやつ・そのほか"),
            ],
        )

    def test_food_tag_group_rules(self):
        from models import FoodTag

        self.session.add_all([
            FoodTag(code="test_celery", name="セロリ", kind="ingredient", group_code="vegetables_mushrooms"),
            FoodTag(code="test_curry2", name="カレー", kind="ingredient"),  # グループなしもよい
        ])
        self.session.flush()
        # 味付けはグループに入れない・ないグループはだめ
        self.assert_rejected(FoodTag(code="test_sour", name="すっぱい", kind="flavor", group_code="snacks_other"))
        self.assert_rejected(FoodTag(code="test_x", name="なにか", kind="ingredient", group_code="unknown"))

    def test_food_tag_group_in_use_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        from models import FoodTag

        self.session.add(FoodTag(code="test_tomato", name="トマト", kind="ingredient", group_code="vegetables_mushrooms"))
        self.session.flush()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM food_tag_groups WHERE code = 'vegetables_mushrooms'"))

    # --- マイグレーションの行き来 ---

    def test_downgrade_stops_when_stock_has_no_expiry(self):
        # 期限なしの在庫があると、元の情報が消えないように 0004 にもどすのを止める
        from sqlalchemy import text

        self.session.add(self.stock(name="期限なしのツナ", quantity=0, **self.no_expiry()))
        self.session.commit()
        household_id = self.household.id
        self.session.close()
        with self.engine.connect() as conn:
            # 0006 より後があっても動くように、今の版をおぼえておく
            head = conn.scalar(text("SELECT version_num FROM alembic_version"))
        try:
            with self.assertRaises(RuntimeError):
                self.command.downgrade(self.config, "0004")
            with self.engine.connect() as conn:
                # 1つのトランザクションなので、とちゅうの版にも残らず、元の版のまま
                self.assertEqual(conn.scalar(text("SELECT version_num FROM alembic_version")), head)
                self.assertIsNone(
                    conn.scalar(text("SELECT expires_on FROM stock_items WHERE name = '期限なしのツナ'"))
                )
        finally:
            with self.engine.begin() as conn:
                conn.execute(text("DELETE FROM households WHERE id = :id"), {"id": household_id})
        self.setUp()

    def test_downgrade_to_0004_and_upgrade_again(self):
        from sqlalchemy import inspect, text

        self.session.close()
        try:
            self.command.downgrade(self.config, "0004")
            names = set(inspect(self.engine).get_table_names())
            self.assertFalse(SHOPPING_TABLES & names)
            with self.engine.connect() as conn:
                self.assertEqual(conn.scalar(text("SELECT count(*) FROM subcategories")), 36)
                self.assertEqual(conn.scalar(text("SELECT count(*) FROM categories WHERE code = 'chilled'")), 0)
                self.assertEqual(
                    conn.scalar(text("SELECT max(sort_order) FROM categories")), 10
                )
        finally:
            self.command.upgrade(self.config, "head")
        self.assertTrue(SHOPPING_TABLES <= set(inspect(self.engine).get_table_names()))
        # tearDown 用に開き直す
        self.setUp()

if __name__ == "__main__":
    unittest.main()
