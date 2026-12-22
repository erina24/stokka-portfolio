"""plans・households・users のマイグレーションと制約のテスト(DB設計 4-1・4-2・4-10b)。

本物の PostgreSQL がいる。開発用の DB をこわさないように、TEST_DATABASE_URL に
テスト専用の DB を入れたときだけ動く(入れなければスキップ)。
このテストは表を作り直す(downgrade base → upgrade head)。

例(docker compose の中、テスト用 DB を作ってから):
    TEST_DATABASE_URL=postgresql://dev:<.env のパスワード>@postgres:5432/rolling_stock_test \\
        python -m unittest discover -s tests -t . -v
"""

import os
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class UsersHouseholdsMigrationTests(unittest.TestCase):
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

    def test_plans_initial_data(self):
        from models import Plan

        plans = {p.code: p for p in self.session.query(Plan).all()}
        self.assertEqual(set(plans), {"free", "light", "family"})
        self.assertEqual(plans["free"].monthly_photo_limit, 5)
        self.assertEqual(plans["light"].monthly_photo_limit, 30)
        self.assertEqual(plans["family"].monthly_photo_limit, 100)
        self.assertEqual(plans["free"].monthly_recipe_limit, 30)
        self.assertEqual(plans["light"].monthly_recipe_limit, 60)
        self.assertEqual(plans["family"].monthly_recipe_limit, 90)
        self.assertEqual(plans["free"].photo_notice_thresholds, [3, 1])
        self.assertEqual(plans["light"].photo_notice_thresholds, [10, 5, 3, 1])
        self.assertEqual(plans["family"].photo_notice_thresholds, [20, 10, 5, 3, 1])
        self.assertEqual(plans["free"].recipe_notice_thresholds, [10, 5, 3, 1])
        self.assertEqual(plans["family"].recipe_notice_thresholds, [20, 10, 5, 3, 1])

    def test_new_household_defaults(self):
        from models import Household

        household = Household()
        self.session.add(household)
        self.session.flush()
        self.session.refresh(household)
        self.assertEqual(household.plan_code, "free")
        self.assertIsNotNone(household.trial_started_at)
        self.assertIsNone(household.cooking_time_minutes)

    def test_cooking_time_must_be_10_20_30(self):
        from sqlalchemy.exc import IntegrityError

        from models import Household

        self.session.add(Household(cooking_time_minutes=15))
        with self.assertRaises(IntegrityError):
            self.session.flush()

    def test_unknown_plan_is_rejected(self):
        from sqlalchemy.exc import IntegrityError

        from models import Household

        self.session.add(Household(plan_code="premium"))
        with self.assertRaises(IntegrityError):
            self.session.flush()

    def test_firebase_uid_is_unique(self):
        from sqlalchemy.exc import IntegrityError

        from models import Household, User

        household = Household()
        self.session.add(household)
        self.session.flush()
        self.session.add_all([
            User(firebase_uid="uid-same", household_id=household.id),
            User(firebase_uid="uid-same", household_id=household.id),
        ])
        with self.assertRaises(IntegrityError):
            self.session.flush()

    def test_deleting_household_deletes_users(self):
        from sqlalchemy import select

        from models import Household, User

        household = Household()
        self.session.add(household)
        self.session.flush()
        self.session.add(User(firebase_uid="uid-cascade", household_id=household.id))
        self.session.flush()
        self.session.delete(household)
        self.session.flush()
        left = self.session.scalars(select(User).where(User.firebase_uid == "uid-cascade")).all()
        self.assertEqual(left, [])

    def test_deleting_household_with_loaded_users(self):
        # household.users を読みこんだあとに家庭を消しても、users が消える(NULL にしない)
        from sqlalchemy import select

        from models import Household, User

        household = Household()
        self.session.add(household)
        self.session.flush()
        self.session.add(User(firebase_uid="uid-loaded", household_id=household.id))
        self.session.flush()
        self.session.expire_all()
        household = self.session.get(Household, household.id)
        self.assertEqual(len(household.users), 1)
        self.session.delete(household)
        self.session.flush()
        left = self.session.scalars(select(User).where(User.firebase_uid == "uid-loaded")).all()
        self.assertEqual(left, [])

    def test_plan_in_use_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        from models import Household

        self.session.add(Household())
        self.session.flush()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM plans WHERE code = 'free'"))

    def test_downgrade_and_upgrade_again(self):
        from sqlalchemy import inspect

        self.session.close()
        self.command.downgrade(self.config, "base")
        names = set(inspect(self.engine).get_table_names())
        self.assertFalse({"plans", "households", "users"} & names)
        self.command.upgrade(self.config, "head")
        names = set(inspect(self.engine).get_table_names())
        self.assertTrue({"plans", "households", "users"} <= names)


if __name__ == "__main__":
    unittest.main()
