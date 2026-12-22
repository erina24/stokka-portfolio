"""マイグレーション 0008(ひな形の「おすすめ」の印)のテスト。

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class ItemTemplateRecommendedTests(unittest.TestCase):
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

        self.session = Session(self.engine)

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    def template(self, **values):
        from sqlalchemy import select

        from models import Category, ItemTemplate

        fish_id = self.session.scalar(select(Category.id).where(Category.code == "fish"))
        template = ItemTemplate(name="さば缶", category_id=fish_id, **values)
        self.session.add(template)
        self.session.flush()
        self.session.refresh(template)
        return template

    def test_not_recommended_by_default(self):
        self.assertIs(self.template().is_recommended, False)

    def test_can_be_recommended(self):
        self.assertIs(self.template(is_recommended=True).is_recommended, True)

    def test_not_null(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        template = self.template()
        with self.assertRaises(IntegrityError):
            self.session.execute(
                text("UPDATE item_templates SET is_recommended = NULL WHERE id = :id"), {"id": template.id}
            )

    def test_downgrade_to_0007_and_upgrade_again(self):
        from sqlalchemy import inspect

        def columns():
            return {c["name"] for c in inspect(self.engine).get_columns("item_templates")}

        self.session.close()
        try:
            self.command.downgrade(self.config, "0007")
            self.assertNotIn("is_recommended", columns())
        finally:
            self.command.upgrade(self.config, "head")
        self.assertIn("is_recommended", columns())
        self.setUp()


if __name__ == "__main__":
    unittest.main()
