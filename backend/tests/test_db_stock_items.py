"""在庫まわりの表(stock_items とマスター)のマイグレーションと制約のテスト(DB設計 4-5〜4-10)。

test_db_users_households.py と同じく、TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StockItemsMigrationTests(unittest.TestCase):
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
        """数で管理する在庫(さば缶 2缶)。overrides で項目を変える。"""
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

    def bulk(self, **overrides):
        """大袋の在庫(米 たっぷり)。"""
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

    def assert_rejected(self, item):
        from sqlalchemy.exc import IntegrityError

        self.session.add(item)
        with self.assertRaises(IntegrityError):
            self.session.flush()

    # --- マスターの初期データ ---

    def test_categories_initial_data(self):
        from models import Category

        codes = [c.code for c in self.session.query(Category).order_by(Category.sort_order)]
        self.assertEqual(
            codes,
            # v0.4 で冷蔵品(chilled)を 水・飲み物 のあとに足した
            ["staple", "fish", "meat", "vegetable", "retort", "soup", "fruit", "drinks", "chilled", "baby", "other"],
        )

    def test_subcategories_initial_data(self):
        from models import Category, Subcategory

        rows = (
            self.session.query(Subcategory.code, Category.code)
            .join(Category, Subcategory.category_id == Category.id)
            .all()
        )
        major_of = dict(rows)
        # 11/21 ひとみの決定(DB設計 v0.3):27 → 36。v0.4 で冷凍野菜・冷蔵品の3つを足して 40
        self.assertEqual(len(major_of), 40)
        self.assertEqual(major_of["rice"], "staple")
        self.assertEqual(major_of["instant_noodles"], "staple")
        self.assertEqual(major_of["canned_fish_in_oil"], "fish")
        self.assertEqual(major_of["canned_fish_seasoned"], "fish")
        self.assertEqual(major_of["canned_and_processed_meat"], "meat")
        self.assertEqual(major_of["retort_curry"], "retort")
        self.assertEqual(major_of["retort_donburi"], "retort")
        self.assertEqual(major_of["roux"], "retort")
        self.assertEqual(major_of["soup_and_miso_soup"], "soup")
        self.assertEqual(major_of["tea_and_drinks"], "drinks")
        self.assertEqual(major_of["canned_beans"], "vegetable")
        self.assertEqual(major_of["infant_formula"], "baby")
        for old in ("canned_fish", "canned_meat", "retort_meals"):
            self.assertNotIn(old, major_of)

    def test_units_and_storage_locations_initial_data(self):
        from models import StorageLocation, Unit

        units = {u.code for u in self.session.query(Unit)}
        self.assertTrue({"can", "bag", "piece", "bottle", "pack", "meal"} <= units)
        places = {s.code for s in self.session.query(StorageLocation)}
        self.assertTrue({"pantry", "fridge", "freezer"} <= places)

    # --- 在庫:登録できる形 ---

    def test_count_item_defaults(self):
        item = self.stock()
        self.session.add(item)
        self.session.flush()
        self.session.refresh(item)
        self.assertEqual(item.expiry_precision, "day")
        self.assertEqual(item.expiry_type, "best_before")
        self.assertEqual(item.input_method, "manual")
        self.assertEqual(item.version, 1)
        self.assertIsNone(item.storage_location_id)

    def test_estimated_expiry_type_is_allowed(self):
        # 精米時期だけわかるお米など:精米から約1か月を「推奨される食べきり目安」として入れる(v0.3)
        from models import Subcategory

        item = self.bulk(subcategory_id=self.master_id(Subcategory, "rice"), expiry_type="estimated")
        self.session.add(item)
        self.session.flush()
        self.assertEqual(item.expiry_type, "estimated")

    def test_bulk_item_can_be_saved(self):
        item = self.bulk(content_amount=Decimal("5000"), content_unit="g")
        self.session.add(item)
        self.session.flush()
        self.assertIsNotNone(item.id)

    def test_quantity_zero_is_allowed(self):
        # 数量が0になった在庫も自動で消さずに残す(DB設計 6章)
        self.session.add(self.stock(quantity=0))
        self.session.flush()

    # --- 在庫:入れられない形 ---

    def test_count_requires_quantity_and_unit(self):
        self.assert_rejected(self.stock(quantity=None))

    def test_count_rejects_unit_missing(self):
        self.assert_rejected(self.stock(unit_id=None))

    def test_count_rejects_remaining_level(self):
        self.assert_rejected(self.stock(remaining_level="full"))

    def test_bulk_rejects_quantity(self):
        self.assert_rejected(self.bulk(quantity=1))

    def test_bulk_rejects_unit(self):
        # 大袋のときは unit_id も NULL(DB設計 v0.2.5、PR #31 のレビュー)
        from models import Unit

        self.assert_rejected(self.bulk(unit_id=self.master_id(Unit, "bag")))

    def test_bulk_requires_remaining_level(self):
        self.assert_rejected(self.bulk(remaining_level=None))

    def test_quantity_range(self):
        for quantity in (-1, 1000):
            with self.subTest(quantity=quantity):
                self.assert_rejected(self.stock(quantity=quantity))
                self.session.rollback()
                self.setUp()

    def test_unknown_values_are_rejected(self):
        cases = [
            {"quantity_type": "box"},
            {"expiry_precision": "year"},
            {"expiry_type": "unknown"},
            {"input_method": "voice"},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assert_rejected(self.stock(**case))
                self.session.rollback()
                self.setUp()
        self.assert_rejected(self.bulk(remaining_level="none"))

    def test_content_amount_rules(self):
        cases = [
            {"content_amount": Decimal("0"), "content_unit": "g"},
            {"content_amount": Decimal("70"), "content_unit": None},
            {"content_amount": None, "content_unit": "ml"},
            {"content_amount": Decimal("70"), "content_unit": "kg"},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assert_rejected(self.stock(**case))
                self.session.rollback()
                self.setUp()

    # --- 外部キー ---

    def test_deleting_household_deletes_stock_items(self):
        from sqlalchemy import select

        from models import Household, StockItem

        self.session.add(self.stock(name="消える在庫"))
        self.session.flush()
        self.session.expire_all()
        household = self.session.get(Household, self.household.id)
        self.assertEqual(len(household.stock_items), 1)
        self.session.delete(household)
        self.session.flush()
        left = self.session.scalars(select(StockItem).where(StockItem.name == "消える在庫")).all()
        self.assertEqual(left, [])

    def test_deleting_template_keeps_stock_item(self):
        from models import Category, ItemTemplate

        template = ItemTemplate(name="さば缶", category_id=self.master_id(Category, "fish"))
        self.session.add(template)
        self.session.flush()
        item = self.stock(item_template_id=template.id, input_method="template")
        self.session.add(item)
        self.session.flush()
        self.session.delete(template)
        self.session.flush()
        self.session.refresh(item)
        self.assertIsNone(item.item_template_id)

    def test_master_in_use_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        self.session.add(self.stock())
        self.session.flush()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM units WHERE code = 'can'"))

    def test_upgrade_clears_ambiguous_subcategories(self):
        # 0002 の「魚の缶詰」「レトルト」の在庫は、0003 で小分類を未設定にして選び直してもらう(#62)
        from sqlalchemy import text

        household_id = self.household.id
        self.session.commit()
        self.session.close()
        insert = text(
            "INSERT INTO stock_items (household_id, name, category_id, subcategory_id, quantity_type, quantity, "
            "unit_id, expires_on) SELECT :hid, :name, s.category_id, s.id, 'count', 1, "
            "(SELECT id FROM units WHERE code = 'can'), DATE '2027-07-31' FROM subcategories s WHERE s.code = :sub"
        )
        try:
            self.command.downgrade(self.config, "0002")
            with self.engine.begin() as conn:
                for name, sub in (("さば缶", "canned_fish"), ("カレー", "retort_meals"), ("コンビーフ", "canned_meat")):
                    conn.execute(insert, {"hid": household_id, "name": name, "sub": sub})
            self.command.upgrade(self.config, "head")
            with self.engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT i.name, c.code, s.code, i.version FROM stock_items i "
                        "JOIN categories c ON c.id = i.category_id "
                        "LEFT JOIN subcategories s ON s.id = i.subcategory_id WHERE i.household_id = :hid"
                    ),
                    {"hid": household_id},
                ).all()
            got = {name: (major, minor, version) for name, major, minor, version in rows}
            self.assertEqual(got["さば缶"], ("fish", None, 2))
            self.assertEqual(got["カレー"], ("retort", None, 2))
            # 肉の缶詰は「肉の缶詰・加工品」にそのまま入る
            self.assertEqual(got["コンビーフ"], ("meat", "canned_and_processed_meat", 1))
        finally:
            self.command.upgrade(self.config, "head")
            with self.engine.begin() as conn:
                conn.execute(text("DELETE FROM households WHERE id = :id"), {"id": household_id})

    def test_downgrade_to_0002_keeps_stock_items(self):
        # 0003 を戻すと 27 種類・前のコードにもどり、在庫は小分類とつながったまま残る
        from sqlalchemy import text

        from models import Subcategory

        item = self.stock(subcategory_id=self.master_id(Subcategory, "canned_fish_in_oil"), name="ツナ缶")
        self.session.add(item)
        self.session.commit()
        household_id = self.household.id
        self.session.close()
        try:
            self.command.downgrade(self.config, "0002")
            with self.engine.connect() as conn:
                count = conn.scalar(text("SELECT count(*) FROM subcategories"))
                code = conn.scalar(
                    text(
                        "SELECT s.code FROM stock_items i JOIN subcategories s ON s.id = i.subcategory_id "
                        "WHERE i.name = 'ツナ缶'"
                    )
                )
                majors = set(conn.scalars(text("SELECT code FROM categories")))
            self.assertEqual(count, 27)
            self.assertEqual(code, "canned_fish")
            self.assertIn("side_dish", majors)
            self.assertIn("water", majors)
        finally:
            self.command.upgrade(self.config, "head")
            with self.engine.begin() as conn:
                conn.execute(text("DELETE FROM households WHERE id = :id"), {"id": household_id})

    def test_downgrade_to_0001_and_upgrade_again(self):
        from sqlalchemy import inspect

        stock_tables = {
            "categories", "subcategories", "units", "storage_locations", "item_templates", "stock_items",
        }
        self.session.rollback()
        self.session.close()
        self.command.downgrade(self.config, "0001")
        names = set(inspect(self.engine).get_table_names())
        self.assertFalse(stock_tables & names)
        self.assertIn("households", names)
        self.command.upgrade(self.config, "head")
        names = set(inspect(self.engine).get_table_names())
        self.assertTrue(stock_tables <= names)
        # tearDown 用に開き直す
        self.setUp()


if __name__ == "__main__":
    unittest.main()
