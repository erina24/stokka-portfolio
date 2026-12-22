"""写真・レシピ提案の回数の上限と、予約・確定・解放を、本物の DB(PostgreSQL)で確かめる(#41)

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く(開発用の DB は使わない)。
上限の数(無料 月5回 など)は、DB の plans・app_settings から読んで確かめる(数字をテストに書きこまない)。
"""

import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock
from uuid import uuid4

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
# 日本時間の 12/15 正午(月の途中・日の途中)
NOW = datetime(2026, 12, 15, 3, 0, tzinfo=UTC)


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class UsageServiceDatabaseTests(unittest.TestCase):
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

        self.uid = "usage-" + uuid4().hex
        self.other_uid = "usage-" + uuid4().hex
        with Session(self.engine) as db:
            self.household_id = SqlAccountRepository(db).create_if_absent(self.uid, None)[0].household_id
            self.other_id = SqlAccountRepository(db).create_if_absent(self.other_uid, None)[0].household_id
        # はじめは、お試しが終わった無料の家庭にする
        self.set_household(trial_started_at=NOW - timedelta(days=60))
        patcher = mock.patch.dict(os.environ, {"STRIPE_SECRET_KEY": "", "STRIPE_WEBHOOK_SECRET": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import Household

        with Session(self.engine) as db, db.begin():
            db.execute(delete(Household).where(Household.id.in_([self.household_id, self.other_id])))

    # --- 道具 ---
    def session(self):
        from sqlalchemy.orm import Session

        return Session(self.engine)

    def set_household(self, **values):
        from models import Household

        with self.session() as db, db.begin():
            household = db.get(Household, self.household_id)
            for name, value in values.items():
                setattr(household, name, value)

    def setting(self, key):
        from models import AppSetting

        with self.session() as db:
            return db.get(AppSetting, key).value

    def plan_limit(self, code, column):
        from models import Plan

        with self.session() as db:
            return getattr(db.get(Plan, code), column)

    def add_rows(self, kind, count, status="completed", at=NOW - timedelta(hours=1), is_counted=True):
        from models import PhotoScan, SuggestionUse

        with self.session() as db, db.begin():
            for _ in range(count):
                done = at if status == "completed" else None
                if kind == "photo":
                    db.add(PhotoScan(household_id=self.household_id, scanned_at=at, status=status,
                                     completed_at=done, is_counted=is_counted))
                else:
                    db.add(SuggestionUse(household_id=self.household_id, used_at=at, status=status,
                                         completed_at=done, kind="today"))

    def call(self, name, *args, **kwargs):
        from services import usage_service

        with self.session() as db:
            return getattr(usage_service, name)(db, self.household_id, *args, **kwargs)

    def assert_error(self, code, name, *args, **kwargs):
        from core.errors import ApiException

        with self.assertRaises(ApiException) as caught:
            self.call(name, *args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    # --- 写真 ---
    def test_photo_after_trial_uses_monthly_plan_limit(self):
        limit = self.plan_limit("free", "monthly_photo_limit")
        quota = self.call("get_quota", "photo", NOW)
        self.assertEqual((quota.period, quota.limit, quota.used), ("month", limit, 0))
        self.add_rows("photo", limit)
        self.assert_error("PHOTO_LIMIT_EXCEEDED", "reserve", "photo", NOW)

    def test_photo_in_trial_uses_daily_limit_and_is_not_counted(self):
        from models import PhotoScan

        self.set_household(trial_started_at=NOW - timedelta(days=1))
        quota = self.call("get_quota", "photo", NOW)
        self.assertEqual((quota.period, quota.limit), ("day", self.setting("trial_daily_photo_limit")))
        scan_id = self.call("reserve", "photo", NOW)
        with self.session() as db:
            self.assertFalse(db.get(PhotoScan, scan_id).is_counted)
        # 前の日(日本時間)の分は、今日の回数に入らない
        self.add_rows("photo", 3, at=NOW - timedelta(days=1), is_counted=False)
        self.assertEqual(self.call("get_quota", "photo", NOW).reserved, 1)
        self.assertEqual(self.call("get_quota", "photo", NOW).used, 0)

    def test_photo_day_and_month_start_at_midnight_in_japan(self):
        # 15:00 UTC on the last day is midnight on the first in Japan.
        before = datetime(2026, 11, 30, 14, 59, 59, tzinfo=UTC)
        after = before + timedelta(seconds=1)
        self.add_rows("photo", 1, at=before)
        self.assertEqual(self.call("get_quota", "photo", before).used, 1)
        self.assertEqual(self.call("get_quota", "photo", after).used, 0)

        self.set_household(trial_started_at=before - timedelta(days=1))
        self.add_rows("photo", 1, at=before, is_counted=False)
        self.assertEqual(self.call("get_quota", "photo", before).used, 1)
        self.assertEqual(self.call("get_quota", "photo", after).used, 0)

    def test_slot_busy_only_counts_fresh_reservations(self):
        limit = self.plan_limit("free", "monthly_photo_limit")
        self.add_rows("photo", limit - 1)
        minutes = self.setting("photo_reservation_minutes")
        # 期限が切れた予約は数えない
        self.add_rows("photo", 1, status="reserved", at=NOW - timedelta(minutes=minutes + 1))
        self.assertIsInstance(self.call("reserve", "photo", NOW), int)
        # 有効な予約で埋まっている → SLOT_BUSY(LIMIT とは分ける)
        self.assert_error("PHOTO_SLOT_BUSY", "reserve", "photo", NOW)

    def test_complete_once_and_expired_is_409(self):
        scan_id = self.call("reserve", "photo", NOW)
        self.call("complete", "photo", scan_id, NOW + timedelta(minutes=1))
        self.assertEqual(self.call("get_quota", "photo", NOW + timedelta(minutes=1)).used, 1)
        # 2回目の確定・期限切れの予約は 409
        self.assert_error("PHOTO_RESERVATION_EXPIRED", "complete", "photo", scan_id, NOW)
        late = self.call("reserve", "photo", NOW)
        minutes = self.setting("photo_reservation_minutes")
        self.assert_error("PHOTO_RESERVATION_EXPIRED", "complete", "photo", late, NOW + timedelta(minutes=minutes + 1))

    def test_release_frees_the_slot(self):
        scan_id = self.call("reserve", "photo", NOW)
        self.call("release", "photo", scan_id)
        self.assertEqual(self.call("get_quota", "photo", NOW).reserved, 0)

    def test_other_household_cannot_complete(self):
        from core.errors import ApiException
        from services import usage_service

        scan_id = self.call("reserve", "photo", NOW)
        with self.session() as db, self.assertRaises(ApiException):
            usage_service.complete(db, self.other_id, "photo", scan_id, NOW)

    def test_light_plan_uses_light_limit(self):
        self.set_household(plan_code="light", current_period_end=NOW + timedelta(days=20))
        self.assertEqual(self.call("get_quota", "photo", NOW).limit, self.plan_limit("light", "monthly_photo_limit"))

    def photo_api(self, model):
        from fastapi.testclient import TestClient

        from main import app
        from tests.test_photo_scan import CATEGORIES, photo_bytes

        for target, replacement in (
            ("routers.photo_scan.SessionLocal", self.session),
            ("services.photo_scan_access.SessionLocal", self.session),
            ("routers.photo_scan.load_scan_categories", lambda: CATEGORIES),
            ("routers.photo_scan.read_stock_photos_with_gemma", model),
            ("core.auth.verify_token", lambda token: {"uid": self.uid if token == "a" else self.other_uid}),
        ):
            self.enterContext(mock.patch(target, replacement))
        payload = photo_bytes()
        client = TestClient(app)
        self.addCleanup(client.close)

        def scan(token="a", second=None):
            files = {"front_image": ("test.jpg", payload, "image/jpeg")}
            if second is not None:
                files["back_image"] = ("test-back.jpg", second, "image/jpeg")
            return client.post("/v1/stocks/scan", files=files, headers={"Authorization": f"Bearer {token}"})

        return scan

    def test_scan_api_releases_failures_and_retries_with_new_reservation(self):
        import json

        from tests.test_photo_scan import answer, photo_bytes

        seen = []

        def model(*_):
            from sqlalchemy import select

            from models import PhotoScan

            with self.session() as db:
                reservation = db.scalars(select(PhotoScan).where(
                    PhotoScan.household_id == self.household_id, PhotoScan.status == "reserved",
                )).one()
                seen.append(reservation.id)
            if len(seen) == 1:
                return json.dumps({"status": "unreadable", "candidate": None, "review_fields": []})
            return answer()

        scan = self.photo_api(model)
        self.assertEqual(scan(second=b"invalid").status_code, 415)
        self.assertEqual(seen, [])
        self.assertEqual(scan().json()["status"], "unreadable")
        self.assertEqual(self.call("get_quota", "photo").reserved, 0)
        self.assertEqual(scan(second=photo_bytes()).json()["status"], "needs_review")
        self.assertNotEqual(*seen)
        quota = self.call("get_quota", "photo")
        self.assertEqual((quota.used, quota.reserved), (1, 0))

    def test_scan_api_parallel_same_household_and_other_household(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from tests.test_photo_scan import answer

        now = datetime.now(UTC)
        limit = self.call("get_quota", "photo", now).limit
        self.add_rows("photo", limit - 1, at=now)
        entered = Event()
        finish = Event()

        def model(*_):
            if not entered.is_set():
                entered.set()
                if not finish.wait(timeout=8):
                    raise RuntimeError("test did not release mock")
            return answer()

        scan = self.photo_api(model)
        with ThreadPoolExecutor(max_workers=1) as workers:
            first = workers.submit(scan)
            try:
                self.assertTrue(entered.wait(timeout=8))
                busy = scan()
                self.assertEqual(busy.status_code, 429)
                self.assertEqual(busy.json()["error"]["code"], "PHOTO_SLOT_BUSY")
                self.assertEqual(scan(token="b").status_code, 200)
            finally:
                finish.set()
            self.assertEqual(first.result(timeout=8).status_code, 200)
        limit_response = scan()
        self.assertEqual(limit_response.status_code, 429)
        self.assertEqual(limit_response.json()["error"]["code"], "PHOTO_LIMIT_EXCEEDED")

    # --- レシピ提案 ---
    def test_recipe_counts_monthly_even_in_trial_and_keeps_kind(self):
        from models import SuggestionUse

        self.set_household(trial_started_at=NOW - timedelta(days=1))
        quota = self.call("get_quota", "recipe", NOW)
        self.assertEqual((quota.period, quota.limit), ("month", self.plan_limit("free", "monthly_recipe_limit")))
        use_id = self.call("reserve", "recipe", NOW, suggestion_kind="three_days")
        with self.session() as db:
            self.assertEqual(db.get(SuggestionUse, use_id).kind, "three_days")
        self.add_rows("recipe", quota.limit)
        self.assert_error("RECIPE_LIMIT_EXCEEDED", "reserve", "recipe", NOW)


    # --- 同時に送られたとき(#151 の後続) ---
    def test_recipe_reserve_at_same_time_takes_only_last_slot(self):
        """同じ家庭から同時に予約しても、のこり1回の枠は1つだけ取れる(家庭の行のロック)"""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from core.errors import ApiException
        from services import usage_service

        limit = self.call("get_quota", "recipe", NOW).limit
        self.add_rows("recipe", limit - 1)
        start = Barrier(2)

        def reserve():
            start.wait(timeout=8)  # 2つの予約を同時に始める
            with self.session() as db:
                try:
                    return usage_service.reserve(db, self.household_id, "recipe", NOW)
                except ApiException as error:
                    return error.code

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(reserve) for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        self.assertEqual(sum(isinstance(result, int) for result in results), 1)
        self.assertEqual([result for result in results if isinstance(result, str)], ["RECIPE_SLOT_BUSY"])

    def test_reserve_decides_time_after_taking_the_lock(self):
        """ほかの処理が家庭の行をロックしているあいだ待っても、予約の時刻はロックをとったあとの時刻になる"""
        import time
        from concurrent.futures import ThreadPoolExecutor

        from sqlalchemy import select

        from models import Household, SuggestionUse
        from services import usage_service

        def reserve():
            with self.session() as db:
                return usage_service.reserve(db, self.household_id, "recipe")  # 時刻は渡さない

        with self.session() as holder:
            holder.scalars(select(Household.id).where(Household.id == self.household_id).with_for_update()).first()
            with ThreadPoolExecutor(max_workers=1) as workers:
                waiting = workers.submit(reserve)
                time.sleep(0.5)  # 予約がロックを待っているあいだに、時間がたつ
                released_at = datetime.now(UTC)
                holder.commit()  # ロックを外す
                use_id = waiting.result(timeout=8)
        with self.session() as db:
            self.assertGreaterEqual(db.get(SuggestionUse, use_id).used_at, released_at)

if __name__ == "__main__":
    unittest.main()
