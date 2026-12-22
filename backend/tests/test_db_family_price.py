"""マイグレーション 0013(DB設計 v0.9)のテスト。

ファミリーの月の値段が 500 円になること・もどすと 200 円になることを確かめる。
TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class FamilyPriceMigrationTests(unittest.TestCase):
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

    def prices(self):
        from sqlalchemy import text

        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT code, monthly_price_yen FROM plans"))
            return dict(rows.all())

    def test_family_price_is_500(self):
        self.assertEqual(self.prices()["family"], 500)

    def test_other_prices_do_not_change(self):
        prices = self.prices()
        self.assertEqual(prices["free"], 0)
        self.assertEqual(prices["light"], 300)

    def test_downgrade_to_0012_and_upgrade_again(self):
        try:
            self.command.downgrade(self.config, "0012")
            prices = self.prices()
            self.assertEqual(prices["family"], 200)
            self.assertEqual(prices["light"], 300)
        finally:
            self.command.upgrade(self.config, "head")
        self.assertEqual(self.prices()["family"], 500)
