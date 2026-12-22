"""マイグレーション 0011(在庫の #タグ・DB設計 v0.7)のテスト。

stock_tags(家庭ごとのタグ)・stock_item_tags(在庫とタグのつながり)。
TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

NEW_TABLES = {"stock_tags", "stock_item_tags"}


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StockTagsMigrationTests(unittest.TestCase):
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
        self.other_household = Household()
        self.session.add_all([self.household, self.other_household])
        self.session.flush()

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    # --- 手伝い ---

    def master_id(self, model, code):
        from sqlalchemy import select

        return self.session.scalar(select(model.id).where(model.code == code))

    def assert_rejected(self, obj, error=None):
        """保存できないことを確かめる。セーブポイントで戻すので、前に入れた行は残る。"""
        from sqlalchemy.exc import IntegrityError

        savepoint = self.session.begin_nested()
        self.session.add(obj)
        with self.assertRaises(error or IntegrityError):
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

    def tag(self, name="体調不良", household=None):
        from models import StockTag

        return StockTag(household_id=(household or self.household).id, name=name)

    # --- 表の形 ---

    def test_tables_and_index_exist(self):
        from sqlalchemy import inspect

        inspector = inspect(self.engine)
        self.assertTrue(NEW_TABLES <= set(inspector.get_table_names()))
        self.assertEqual(
            {c["name"] for c in inspector.get_columns("stock_tags")},
            {"id", "household_id", "name", "created_at", "updated_at"},
        )
        self.assertEqual(
            inspector.get_pk_constraint("stock_item_tags")["constrained_columns"], ["stock_item_id", "tag_id"]
        )
        indexes = {i["name"] for i in inspector.get_indexes("stock_item_tags")}
        self.assertIn("ix_stock_item_tags_tag_id", indexes)

    # --- タグを付ける・しぼる ---

    def test_add_tags_to_stock_and_filter(self):
        from sqlalchemy import select

        from models import StockItem, StockItemTag

        sick, camp = self.tag("体調不良"), self.tag("キャンプ")
        porridge = self.stock(name="おかゆ", tags=[sick])
        mackerel = self.stock(name="さば缶", tags=[sick, camp])
        water = self.stock(name="水")
        self.session.add_all([porridge, mackerel, water])
        self.session.flush()

        # 在庫一覧でタグを押したとき:その家庭の、そのタグが付いた在庫だけ
        stmt = (
            select(StockItem.name)
            .join(StockItemTag, StockItemTag.stock_item_id == StockItem.id)
            .where(StockItem.household_id == self.household.id, StockItemTag.tag_id == sick.id)
            .order_by(StockItem.name)
        )
        self.assertEqual(self.session.scalars(stmt).all(), ["おかゆ", "さば缶"])
        self.session.expire_all()
        self.assertEqual([t.name for t in self.session.get(StockItem, mackerel.id).tags], ["キャンプ", "体調不良"])
        self.assertEqual(self.session.get(StockItem, water.id).tags, [])

    def test_candidates_are_tags_of_the_household(self):
        # 一度使ったタグは候補に出る(ほかの家庭のタグは出ない)
        from sqlalchemy import select

        from models import StockTag

        self.session.add_all(
            [self.tag("子どもの風邪用"), self.tag("キャンプ"), self.tag("ほかの家", self.other_household)]
        )
        self.session.flush()
        names = self.session.scalars(
            select(StockTag.name).where(StockTag.household_id == self.household.id).order_by(StockTag.name)
        ).all()
        self.assertEqual(names, ["キャンプ", "子どもの風邪用"])

    # --- 名前の決まり ---

    def test_same_name_once_per_household(self):
        self.session.add(self.tag("体調不良"))
        self.session.flush()
        self.assert_rejected(self.tag("体調不良"))
        # ほかの家庭なら同じ名前でもよい
        self.session.add(self.tag("体調不良", self.other_household))
        self.session.flush()

    def test_name_rules(self):
        for name in ["", " ", "体調不良 ", " 体調不良", "#体調不良", "＃体調不良"]:
            with self.subTest(name=name):
                self.assert_rejected(self.tag(name))
        # 途中の空白・「#」はよい
        self.session.add_all([self.tag("子ども 風邪"), self.tag("C#")])
        self.session.flush()

    def test_name_max_20(self):
        from sqlalchemy.exc import DataError

        self.session.add(self.tag("あ" * 20))
        self.session.flush()
        self.assert_rejected(self.tag("い" * 21), DataError)

    def test_same_tag_once_per_stock(self):
        from models import StockItemTag

        tag, stock = self.tag(), self.stock()
        self.session.add_all([tag, stock])
        self.session.flush()
        self.session.add(StockItemTag(stock_item_id=stock.id, tag_id=tag.id))
        self.session.flush()
        self.assert_rejected(StockItemTag(stock_item_id=stock.id, tag_id=tag.id))

    def test_needs_existing_stock_and_tag(self):
        from models import StockItemTag

        tag = self.tag()
        self.session.add(tag)
        self.session.flush()
        self.assert_rejected(StockItemTag(stock_item_id=999999999, tag_id=tag.id))

    # --- 消したときの動き ---

    def test_delete_stock_keeps_tag(self):
        # 在庫を消しても、タグは候補として残る
        from sqlalchemy import delete, func, select

        from models import StockItem, StockItemTag, StockTag

        tag = self.tag()
        stock = self.stock(tags=[tag])
        self.session.add(stock)
        self.session.flush()
        self.session.execute(delete(StockItem).where(StockItem.id == stock.id))
        self.assertEqual(self.session.scalar(select(func.count()).select_from(StockItemTag)), 0)
        self.assertIsNotNone(self.session.scalar(select(StockTag.id).where(StockTag.id == tag.id)))

    def test_delete_tag_keeps_stock(self):
        # タグを消したら、在庫からはずれるだけ(在庫は残る)
        from sqlalchemy import delete, func, select

        from models import StockItem, StockItemTag, StockTag

        tag = self.tag()
        stock = self.stock(tags=[tag])
        self.session.add(stock)
        self.session.flush()
        self.session.execute(delete(StockTag).where(StockTag.id == tag.id))
        self.assertEqual(self.session.scalar(select(func.count()).select_from(StockItemTag)), 0)
        self.assertIsNotNone(self.session.scalar(select(StockItem.id).where(StockItem.id == stock.id)))

    def test_delete_household_deletes_tags(self):
        from sqlalchemy import delete, func, select

        from models import Household, StockItemTag, StockTag

        tag = self.tag()
        self.session.add(self.stock(tags=[tag]))
        self.session.add(self.tag("キャンプ", self.other_household))
        self.session.flush()
        self.session.execute(delete(Household).where(Household.id == self.household.id))
        self.assertEqual(
            self.session.scalars(select(StockTag.name)).all(), ["キャンプ"]
        )
        self.assertEqual(self.session.scalar(select(func.count()).select_from(StockItemTag)), 0)

    def test_orm_delete_stock_with_tags(self):
        # ORM で在庫を消しても(API の DELETE と同じ)、つながりだけ消える
        from sqlalchemy import func, select

        from models import StockItemTag, StockTag

        tag = self.tag()
        stock = self.stock(tags=[tag])
        self.session.add(stock)
        self.session.flush()
        self.session.delete(stock)
        self.session.flush()
        self.assertEqual(self.session.scalar(select(func.count()).select_from(StockItemTag)), 0)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(StockTag)), 1)

    # --- もどす ---

    def test_downgrade_to_0010_and_upgrade_again(self):
        from sqlalchemy import inspect

        def tables():
            return set(inspect(self.engine).get_table_names())

        self.session.close()
        try:
            self.command.downgrade(self.config, "0010")
            self.assertFalse(NEW_TABLES & tables())
            self.assertIn("stock_items", tables())
            self.assertIn("family_members", tables())
        finally:
            self.command.upgrade(self.config, "head")
        self.assertTrue(NEW_TABLES <= tables())
        self.setUp()


if __name__ == "__main__":
    unittest.main()
