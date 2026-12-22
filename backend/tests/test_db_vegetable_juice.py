"""マイグレーション 0007(野菜ジュースを副菜のグループに)のテスト。

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

GROUP_SQL = "SELECT stockpile_group_code FROM subcategories WHERE code = 'vegetable_juice'"


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class VegetableJuiceGroupTests(unittest.TestCase):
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

    def group(self):
        from sqlalchemy import text

        with self.engine.connect() as conn:
            return conn.scalar(text(GROUP_SQL))

    def test_vegetable_juice_is_side_dish(self):
        self.assertEqual(self.group(), "side_dish")

    def test_downgrade_to_0006_and_upgrade_again(self):
        try:
            self.command.downgrade(self.config, "0006")
            self.assertEqual(self.group(), "ready_to_eat")
        finally:
            self.command.upgrade(self.config, "head")
        self.assertEqual(self.group(), "side_dish")


if __name__ == "__main__":
    unittest.main()
