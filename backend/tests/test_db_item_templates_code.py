"""マイグレーション 0009(ひな形の目印のコード item_templates.code)のテスト。

seed スクリプトがひな形をコードで見分けて、同じコードの行を上書きできることを確かめる。
TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class ItemTemplateCodeTests(unittest.TestCase):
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
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from models import Category

        self.session = Session(self.engine)
        self.fish_id = self.session.scalar(select(Category.id).where(Category.code == "fish"))

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    def template(self, **values):
        from models import ItemTemplate

        values = {"name": "さば缶", "category_id": self.fish_id, **values}
        return ItemTemplate(**values)

    def test_code_is_unique(self):
        from sqlalchemy.exc import IntegrityError

        self.session.add(self.template(code="canned_mackerel"))
        self.session.flush()
        savepoint = self.session.begin_nested()
        self.session.add(self.template(code="canned_mackerel", name="さば缶(みそ煮)"))
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    def test_code_can_be_empty(self):
        # code なしのひな形も作れる(ほかのテスト・ブランチを壊さないため)。NULL は何行でもよい
        self.session.add_all([self.template(), self.template(name="ツナ缶")])
        self.session.flush()

    def test_seed_upsert_keeps_id(self):
        # seed の上書き:同じ code なら名前を変えても id は変わらない(在庫の item_template_id がずれない)
        from sqlalchemy import select
        from sqlalchemy.dialects.postgresql import insert

        from models import ItemTemplate

        def upsert(name):
            stmt = insert(ItemTemplate).values(code="canned_mackerel", name=name, category_id=self.fish_id)
            stmt = stmt.on_conflict_do_update(index_elements=["code"], set_={"name": stmt.excluded.name})
            self.session.execute(stmt)
            return self.session.scalar(select(ItemTemplate.id).where(ItemTemplate.code == "canned_mackerel"))

        first = upsert("さば缶")
        second = upsert("さば水煮缶")
        self.assertEqual(first, second)
        self.session.expire_all()
        self.assertEqual(self.session.get(ItemTemplate, first).name, "さば水煮缶")

    def test_downgrade_to_0008_and_upgrade_again(self):
        from sqlalchemy import inspect

        def columns():
            return {c["name"] for c in inspect(self.engine).get_columns("item_templates")}

        self.session.close()
        try:
            self.command.downgrade(self.config, "0008")
            self.assertNotIn("code", columns())
            self.assertIn("is_recommended", columns())
        finally:
            self.command.upgrade(self.config, "head")
        self.assertIn("code", columns())
        self.setUp()


if __name__ == "__main__":
    unittest.main()
