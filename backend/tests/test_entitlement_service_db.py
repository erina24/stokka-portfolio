"""共通の判定を、本物の DB(PostgreSQL)の値で確かめる(決済・12/3)

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く(開発用の DB は使わない)。
お試しの日数は app_settings の値を読んで確かめる(#123 で 7 → 14 になっても、このテストは変えなくてよい)。
"""

import os
import unittest
from datetime import datetime, time, timedelta
from unittest import mock
from uuid import uuid4

from core.entitlement import JST

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class EntitlementServiceDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine
        from sqlalchemy.engine import make_url

        url = make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg")
        cls.engine = create_engine(url)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(config, "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from services.account_repository import SqlAccountRepository

        with Session(self.engine) as db:
            self.user, _ = SqlAccountRepository(db).create_if_absent("entitlement-test-" + uuid4().hex, None)
        self.household_id = self.user.household_id
        # 決済の鍵がない状態で確かめる(本物の鍵は使わない)
        patcher = mock.patch.dict(os.environ, {"STRIPE_SECRET_KEY": "", "STRIPE_WEBHOOK_SECRET": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import Household

        with Session(self.engine) as db, db.begin():
            db.execute(delete(Household).where(Household.id == self.household_id))

    def trial_days(self) -> int:
        from sqlalchemy.orm import Session

        from models import AppSetting

        with Session(self.engine) as db:
            return db.get(AppSetting, "trial_days").value

    def judge(self, days_after_start: float, **household_values):
        """家庭の値を変えてから、登録の何日あとかで判定する"""
        from sqlalchemy.orm import Session

        from models import Household
        from services.entitlement_service import get_entitlement

        with Session(self.engine) as db, db.begin():
            household = db.get(Household, self.household_id)
            for name, value in household_values.items():
                setattr(household, name, value)
        with Session(self.engine) as db:
            household = db.get(Household, self.household_id)
            now = household.trial_started_at + timedelta(days=days_after_start)
            return get_entitlement(db, self.household_id, now=now), household.trial_started_at

    def test_new_household_is_free_and_in_trial(self):
        result, started = self.judge(1)
        self.assertEqual(result.plan_code, "free")
        self.assertTrue(result.is_trial)
        self.assertEqual(result.trial_days_left, self.trial_days() - 1)
        # 登録した日(日本時間)の翌日から数えて、最後の日の 23:59:59 まで
        last_day = started.astimezone(JST).date() + timedelta(days=self.trial_days())
        self.assertEqual(result.trial_ends_at, datetime.combine(last_day, time(23, 59, 59), tzinfo=JST))
        self.assertTrue(result.paid_features_enabled)
        # 鍵がないので支払いはできない
        self.assertFalse(result.billing_available)

    def test_free_after_trial_cannot_use_paid_features(self):
        result, _ = self.judge(self.trial_days() + 1)
        self.assertFalse(result.is_trial)
        self.assertFalse(result.paid_features_enabled)

    def test_light_with_period_end_can_use_paid_features(self):
        from sqlalchemy.orm import Session

        from models import Household

        with Session(self.engine) as db:
            started = db.get(Household, self.household_id).trial_started_at
        end = started + timedelta(days=60)
        result, _ = self.judge(self.trial_days() + 1, plan_code="light", current_period_end=end)
        self.assertEqual(result.plan_code, "light")
        self.assertTrue(result.paid_features_enabled)
        self.assertEqual(result.current_period_end, end)

    def test_unknown_household_is_404(self):
        from sqlalchemy.orm import Session

        from core.errors import ApiException
        from services.entitlement_service import get_entitlement

        with Session(self.engine) as db, self.assertRaises(ApiException) as caught:
            get_entitlement(db, 999_999_999_999)
        self.assertEqual(caught.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
