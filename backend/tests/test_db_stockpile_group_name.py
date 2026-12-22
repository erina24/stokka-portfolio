"""マイグレーション 0014(DB設計 v1.0)のテスト。

備蓄のめやすのグループ water の名前が「水・飲み物」になること・もどすと「水」になることを確かめる。
TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StockpileGroupNameMigrationTests(unittest.TestCase):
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

    def names(self):
        from sqlalchemy import text

        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT code, name FROM stockpile_groups"))
            return dict(rows.all())

    def test_water_group_name_is_water_and_drinks(self):
        self.assertEqual(self.names()["water"], "水・飲み物")

    def test_other_group_names_do_not_change(self):
        names = self.names()
        self.assertEqual(names["staple"], "主食")
        self.assertEqual(names["main_dish"], "主菜")
        self.assertEqual(names["side_dish"], "副菜")
        self.assertEqual(names["ready_to_eat"], "そのまま食べられる物")

    def test_only_drinking_water_counts_for_water_group(self):
        from sqlalchemy import text

        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT code FROM subcategories WHERE stockpile_group_code = 'water'"))
            self.assertEqual([r[0] for r in rows], ["drinking_water"])

    def test_downgrade_to_0013_and_upgrade_again(self):
        try:
            self.command.downgrade(self.config, "0013")
            self.assertEqual(self.names()["water"], "水")
        finally:
            self.command.upgrade(self.config, "head")
        self.assertEqual(self.names()["water"], "水・飲み物")
