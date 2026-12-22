"""SqlAccountRepository のテスト(本物の PostgreSQL がいる)

- ぱんさんの tests/test_db_users_households.py と同じく、TEST_DATABASE_URL に
  テスト専用の DB を入れたときだけ動く(入れなければスキップ)。開発用の DB はこわさない
- 表は Alembic で作り直す(downgrade base → upgrade head)

例(docker compose の中、テスト用 DB を作ってから):
    TEST_DATABASE_URL=postgresql://<ユーザー>:<パスワード>@postgres:5432/rolling_stock_test \\
        python -m unittest discover -s tests -t . -v
"""

import os
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class SqlAccountRepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine

        from database import get_database_url

        config = Config(str(BACKEND_DIR / "alembic.ini"))
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        cls.engine = create_engine(get_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy import text
        from sqlalchemy.orm import Session

        from services.account_repository import SqlAccountRepository

        # テストごとに users・households を空にする
        with self.engine.begin() as conn:
            conn.execute(text("TRUNCATE users, households RESTART IDENTITY CASCADE"))
        self.session = Session(self.engine)
        self.repo = SqlAccountRepository(self.session)

    def tearDown(self):
        self.session.close()

    # ---- 正常 ----
    def test_初めてなら家庭とユーザーができる(self):
        account, created = self.repo.create_if_absent("uid-tanaka", "tanaka@example.com")
        self.assertTrue(created)
        self.assertFalse(account.family_setup_complete)
        self.assertEqual(self.repo.find_by_uid("uid-tanaka"), account)

    def test_2回目は家庭が増えない(self):
        from sqlalchemy import func, select

        from models import Household

        first, _ = self.repo.create_if_absent("uid-tanaka", None)
        second, created = self.repo.create_if_absent("uid-tanaka", None)
        self.assertFalse(created)
        self.assertEqual(first, second)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(Household)), 1)

    def test_新しい家庭は無料プランでお試しが始まる(self):
        from models import Household

        account, _ = self.repo.create_if_absent("uid-tanaka", None)
        household = self.session.get(Household, account.household_id)
        self.assertEqual(household.plan_code, "free")
        self.assertIsNotNone(household.trial_started_at)

    def test_ちがう人は別の家庭(self):
        a, _ = self.repo.create_if_absent("uid-tanaka", None)
        b, _ = self.repo.create_if_absent("uid-suzuki", None)
        self.assertNotEqual(a.household_id, b.household_id)

    def test_同時に作られていたら家庭は増えず今の情報を返す(self):
        # PR #53 えなさんの指摘②:UNIQUE 違反 → ロールバック → 探し直す 流れ
        from unittest import mock

        from sqlalchemy import func, select

        from models import Household

        first, _ = self.repo.create_if_absent("uid-tanaka", None)
        real_find = self.repo._find_user
        calls = []

        def find_missing_first_time(uid):
            # 1回目は「まだいない」と答える = ほかのリクエストが先に作った直後の状態をまねる
            calls.append(uid)
            return None if len(calls) == 1 else real_find(uid)

        with mock.patch.object(self.repo, "_find_user", side_effect=find_missing_first_time):
            account, created = self.repo.create_if_absent("uid-tanaka", None)

        self.assertFalse(created)
        self.assertEqual(account, first)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(Household)), 1)

    # ---- 異常 ----
    def test_まだいない人は見つからない(self):
        self.assertIsNone(self.repo.find_by_uid("uid-nobody"))
