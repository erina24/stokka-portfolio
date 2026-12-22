"""決済の API(GET /v1/billing/plans・GET /v1/billing/subscription・POST /v1/billing/checkout-sessions・
GET /v1/billing/usage)を本物の DB(PostgreSQL)で確かめる(決済・12/3)。Firebase の確認と Stripe は差しかえる(本物の Stripe は呼ばない)。

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く(開発用の DB は使わない)。
テストで使う鍵・値段の ID は、形だけまねた、意味のない文字です。
"""

import os
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import auth
from core.billing_config import BillingConfig
from core.errors import register_error_handlers

# import のときに DB の URL の形だけいるので、仮の URL を入れておく
with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused"}):
    from routers import billing, family

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
FAKE_CONFIG = BillingConfig(secret_key="sk_test_" + "dummy-not-a-real-key")
FAKE_PRICE_ID = "price_" + "dummy-not-a-real-price"
BASE_URL = "http://localhost:3002"
CHECKOUT_URL = "https://checkout.stripe.com/c/pay/dummy"
PORTAL_URL = "https://billing.stripe.com/p/session/dummy"


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class BillingApiDatabaseTests(unittest.TestCase):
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

        from models import Plan
        from services.account_repository import SqlAccountRepository
        from services.billing_service import BillingService

        self.uid = "billing-test-" + uuid4().hex
        with Session(self.engine) as db:
            self.household_id = SqlAccountRepository(db).create_if_absent(self.uid, None)[0].household_id
        # ライトの値段の ID は、テストのあいだだけ入れて、あとで元にもどす
        with Session(self.engine) as db, db.begin():
            light = db.get(Plan, "light")
            self.original_price_id = light.stripe_price_id
            light.stripe_price_id = FAKE_PRICE_ID

        # 差しかえる部分(テストごとに変えられる)
        self.config = FAKE_CONFIG
        self.base_url = BASE_URL
        self.sent_params = []
        self.stripe_result = SimpleNamespace(url=CHECKOUT_URL)
        self.retrieved = None  # Stripe に聞いたときの答え(テストごとに入れる)
        self.portal_params = []
        self.subscription = None  # Stripe に契約を聞いたときの答え(テストごとに入れる)
        self.subscription_asked = []
        self.modified = []  # 解約の取り消しで Stripe に頼んだ中身
        self.portal_result = SimpleNamespace(url=PORTAL_URL)

        def create_session(config, params):
            self.sent_params.append(params)
            if isinstance(self.stripe_result, Exception):
                raise self.stripe_result
            return self.stripe_result

        def create_portal_session(config, params):
            self.portal_params.append(params)
            if isinstance(self.portal_result, Exception):
                raise self.portal_result
            return self.portal_result

        def retrieve_subscription(config, subscription_id):
            self.subscription_asked.append(subscription_id)
            if isinstance(self.subscription, Exception):
                raise self.subscription
            return self.subscription

        def modify_subscription(config, subscription_id, params):
            self.modified.append((subscription_id, params))
            return self.light_subscription(cancel_at_period_end=False)

        def get_test_db():
            with Session(self.engine) as db:
                yield db

        def get_test_service():
            with Session(self.engine) as db:
                yield BillingService(
                    db,
                    config_reader=lambda: self.config,
                    base_url_reader=lambda: self.base_url,
                    create_session=create_session,
                    retrieve_session=lambda config, session_id: self.retrieved,
                    create_portal_session=create_portal_session,
                    retrieve_subscription=retrieve_subscription,
                    modify_subscription=modify_subscription,
                )

        app = FastAPI()
        register_error_handlers(app)
        app.include_router(billing.router)
        app.dependency_overrides[family.get_db] = get_test_db
        app.dependency_overrides[billing.get_billing_service] = get_test_service
        self.client = TestClient(app, raise_server_exceptions=False)
        patcher = mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": self.uid})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import Household, Plan

        with Session(self.engine) as db, db.begin():
            db.get(Plan, "light").stripe_price_id = self.original_price_id
            db.execute(delete(Household).where(Household.id == self.household_id))
        self.client.close()

    def request(self, method, path, **kwargs):
        return self.client.request(method, "/v1/billing" + path, headers={"Authorization": "Bearer t"}, **kwargs)

    def set_household(self, **values):
        from sqlalchemy.orm import Session

        from models import Household

        with Session(self.engine) as db, db.begin():
            household = db.get(Household, self.household_id)
            for name, value in values.items():
                setattr(household, name, value)

    # --- GET /v1/billing/plans ---
    def test_plans_shows_free_and_light_only(self):
        response = self.request("GET", "/plans")
        self.assertEqual(response.status_code, 200, response.text)
        plans = response.json()["plans"]
        self.assertEqual([plan["code"] for plan in plans], ["free", "light"])
        self.assertEqual([plan["can_checkout"] for plan in plans], [False, True])

    def test_plans_cannot_checkout_without_keys(self):
        self.config = None
        plans = self.request("GET", "/plans").json()["plans"]
        self.assertEqual([plan["can_checkout"] for plan in plans], [False, False])

    def test_plans_needs_login(self):
        response = self.client.get("/v1/billing/plans")
        self.assertEqual(response.status_code, 401)

    # --- GET /v1/billing/subscription ---
    def test_subscription_of_new_household_is_free_and_trial(self):
        response = self.request("GET", "/subscription")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["plan_code"], "free")
        self.assertTrue(body["is_trial"])
        self.assertTrue(body["paid_features_enabled"])
        self.assertIsNone(body["current_period_end"])

    # --- GET /v1/billing/usage ---
    def add_usage_rows(self, at):
        """写真と提案に、確定1つ・処理中の予約1つずつを入れる(予約は used に入れない)"""
        from sqlalchemy.orm import Session

        from models import PhotoScan, SuggestionUse

        with Session(self.engine) as db, db.begin():
            for status in ("completed", "reserved"):
                done = at if status == "completed" else None
                db.add(PhotoScan(household_id=self.household_id, scanned_at=at, status=status,
                                 completed_at=done, is_counted=False))
                db.add(SuggestionUse(household_id=self.household_id, used_at=at, status=status,
                                     completed_at=done, kind="today"))

    def read_limits(self):
        from sqlalchemy.orm import Session

        from models import AppSetting, Plan

        with Session(self.engine) as db:
            free = db.get(Plan, "free")
            trial_photo = db.get(AppSetting, "trial_daily_photo_limit").value
            return trial_photo, free.monthly_photo_limit, free.monthly_recipe_limit

    def test_usage_in_trial_counts_photo_by_day_and_recipe_by_month(self):
        trial_photo, _, recipe = self.read_limits()
        self.add_usage_rows(datetime.now(UTC) - timedelta(seconds=1))
        response = self.request("GET", "/usage")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["photo"], {"period": "day", "limit": trial_photo, "used": 1, "remaining": trial_photo - 1})
        self.assertEqual(body["recipe"], {"period": "month", "limit": recipe, "used": 1, "remaining": recipe - 1})

    def test_usage_after_trial_uses_free_monthly_limits(self):
        _, photo, recipe = self.read_limits()
        self.set_household(trial_started_at=datetime.now(UTC) - timedelta(days=60))
        body = self.request("GET", "/usage").json()
        self.assertEqual(body["photo"], {"period": "month", "limit": photo, "used": 0, "remaining": photo})
        self.assertEqual(body["recipe"], {"period": "month", "limit": recipe, "used": 0, "remaining": recipe})

    def test_usage_needs_login(self):
        response = self.client.get("/v1/billing/usage")
        self.assertEqual(response.status_code, 401)

    # --- POST /v1/billing/checkout-sessions ---
    def test_checkout_returns_stripe_url_and_sends_household(self):
        response = self.request("POST", "/checkout-sessions", json={"plan_code": "light"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"checkout_url": CHECKOUT_URL})
        params = self.sent_params[0]
        household = str(self.household_id)
        self.assertEqual(params["mode"], "subscription")
        self.assertEqual(params["line_items"], [{"price": FAKE_PRICE_ID, "quantity": 1}])
        self.assertEqual(params["client_reference_id"], household)
        self.assertEqual(params["metadata"], {"household_id": household})
        self.assertEqual(params["subscription_data"], {"metadata": {"household_id": household}})
        self.assertEqual(params["success_url"], BASE_URL + "/plans/success?session_id={CHECKOUT_SESSION_ID}")
        self.assertEqual(params["cancel_url"], BASE_URL + "/plans/cancel")
        self.assertNotIn("customer", params)

    def test_checkout_reuses_stripe_customer(self):
        self.set_household(stripe_customer_id="cus_" + "dummy")
        self.request("POST", "/checkout-sessions", json={"plan_code": "light"})
        self.assertEqual(self.sent_params[0]["customer"], "cus_dummy")

    def test_checkout_rejects_free_family_and_unknown_plans(self):
        for code in ("free", "family", "gold"):
            with self.subTest(code=code):
                response = self.request("POST", "/checkout-sessions", json={"plan_code": code})
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["code"], "PLAN_NOT_AVAILABLE")
        self.assertEqual(self.sent_params, [])

    def test_checkout_rejects_extra_fields(self):
        # 家庭 ID や値段を画面から送っても使わない(422)
        response = self.request("POST", "/checkout-sessions", json={"plan_code": "light", "household_id": 1})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")

    def test_checkout_without_setup_is_503(self):
        for name in ("config", "base_url"):
            with self.subTest(missing=name):
                setattr(self, name, None)
                response = self.request("POST", "/checkout-sessions", json={"plan_code": "light"})
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.json()["error"]["code"], "BILLING_NOT_CONFIGURED")
                self.config, self.base_url = FAKE_CONFIG, BASE_URL
        self.assertEqual(self.sent_params, [])

    def test_checkout_when_already_paid_is_409(self):
        self.set_household(plan_code="light", current_period_end=datetime.now(UTC) + timedelta(days=20))
        response = self.request("POST", "/checkout-sessions", json={"plan_code": "light"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "ALREADY_SUBSCRIBED")

    def test_checkout_after_paid_period_ended_is_allowed(self):
        # 解約して期限が過ぎたら、もう一度申しこめる
        self.set_household(plan_code="light", current_period_end=datetime.now(UTC) - timedelta(days=1))
        response = self.request("POST", "/checkout-sessions", json={"plan_code": "light"})
        self.assertEqual(response.status_code, 200, response.text)

    def test_stripe_error_is_502_without_details(self):
        self.stripe_result = stripe.APIConnectionError("secret detail")
        response = self.request("POST", "/checkout-sessions", json={"plan_code": "light"})
        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()["error"]["code"], "BILLING_SERVICE_UNAVAILABLE")
        self.assertNotIn("secret detail", response.text)

    # --- POST /v1/billing/checkout-sessions/{id}/sync(Stripe に聞いて反映する) ---
    def paid_session(self, household=None, status="complete", payment="paid"):
        period_end = int((datetime.now(UTC) + timedelta(days=30)).timestamp())
        item = {"price": {"id": FAKE_PRICE_ID}, "current_period_end": period_end}
        return {
            "id": "cs_test_dummy",
            "client_reference_id": str(household or self.household_id),
            "customer": "cus_sync",
            "status": status,
            "payment_status": payment,
            "subscription": {"id": "sub_sync", "status": "active", "items": {"data": [item]}},
        }

    def test_sync_after_paid_makes_light(self):
        self.retrieved = self.paid_session()
        response = self.request("POST", "/checkout-sessions/cs_test_dummy/sync")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["plan_code"], "light")
        self.assertTrue(body["paid_features_enabled"])
        self.assertIsNotNone(body["current_period_end"])

    def test_sync_not_finished_keeps_free(self):
        self.retrieved = self.paid_session(status="open", payment="unpaid")
        body = self.request("POST", "/checkout-sessions/cs_test_dummy/sync").json()
        self.assertEqual(body["plan_code"], "free")

    def test_sync_other_household_or_bad_id_is_404(self):
        self.retrieved = self.paid_session(household=999_999_999)
        for path in ("/checkout-sessions/cs_test_dummy/sync", "/checkout-sessions/not-a-session/sync"):
            with self.subTest(path=path):
                response = self.request("POST", path)
                self.assertEqual(response.status_code, 404, response.text)
                self.assertEqual(response.json()["error"]["code"], "CHECKOUT_SESSION_NOT_FOUND")

    def test_sync_without_keys_is_503(self):
        self.config = None
        response = self.request("POST", "/checkout-sessions/cs_test_dummy/sync")
        self.assertEqual(response.status_code, 503)

    # --- POST /v1/billing/portal-sessions(解約の画面・12/14〜15) ---
    def test_portal_opens_cancel_flow_for_household_subscription(self):
        self.set_household(stripe_customer_id="cus_" + "dummy", stripe_subscription_id="sub_" + "dummy")
        response = self.request("POST", "/portal-sessions")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"portal_url": PORTAL_URL})
        # この家庭のお客さん・契約だけを送る。解約を確定したら、自動でプランの画面に戻る
        back = BASE_URL + "/plans?from=portal"
        self.assertEqual(
            self.portal_params,
            [
                {
                    "customer": "cus_dummy",
                    "return_url": back,
                    "flow_data": {
                        "type": "subscription_cancel",
                        "subscription_cancel": {"subscription": "sub_dummy"},
                        "after_completion": {"type": "redirect", "redirect": {"return_url": back}},
                    },
                }
            ],
        )

    def test_portal_without_subscription_is_409(self):
        for values in ({}, {"stripe_customer_id": "cus_" + "dummy"}):
            with self.subTest(values=values):
                self.set_household(**values)
                response = self.request("POST", "/portal-sessions")
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json()["error"]["code"], "NO_BILLING_ACCOUNT")
        self.assertEqual(self.portal_params, [])

    def test_portal_when_already_canceling_is_409(self):
        self.set_household(
            stripe_customer_id="cus_" + "dummy", stripe_subscription_id="sub_" + "dummy", cancel_at_period_end=True
        )
        response = self.request("POST", "/portal-sessions")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "ALREADY_CANCELING")
        self.assertEqual(self.portal_params, [])

    def test_portal_without_setup_is_503(self):
        self.set_household(stripe_customer_id="cus_" + "dummy", stripe_subscription_id="sub_" + "dummy")
        for name in ("config", "base_url"):
            with self.subTest(missing=name):
                setattr(self, name, None)
                response = self.request("POST", "/portal-sessions")
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.json()["error"]["code"], "BILLING_NOT_CONFIGURED")
                self.config, self.base_url = FAKE_CONFIG, BASE_URL
        self.assertEqual(self.portal_params, [])

    def test_portal_stripe_error_is_502_without_details(self):
        self.set_household(stripe_customer_id="cus_" + "dummy", stripe_subscription_id="sub_" + "dummy")
        self.portal_result = stripe.APIConnectionError("secret detail")
        response = self.request("POST", "/portal-sessions")
        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()["error"]["code"], "BILLING_SERVICE_UNAVAILABLE")
        self.assertNotIn("secret detail", response.text)

    def test_portal_needs_login(self):
        response = self.client.post("/v1/billing/portal-sessions")
        self.assertEqual(response.status_code, 401)

    # --- POST /v1/billing/subscription/sync(ポータルから戻ったときの反映・12/15) ---
    def light_subscription(self, **values):
        period_end = int((datetime.now(UTC) + timedelta(days=20)).timestamp())
        item = {"price": {"id": FAKE_PRICE_ID}, "current_period_end": period_end}
        return {"id": "sub_portal", "customer": "cus_portal", "status": "active", "items": {"data": [item]}} | values

    def set_light(self):
        self.set_household(
            plan_code="light",
            current_period_end=datetime.now(UTC) + timedelta(days=20),
            stripe_customer_id="cus_portal",
            stripe_subscription_id="sub_portal",
        )

    def test_new_household_is_not_canceling(self):
        body = self.request("GET", "/subscription").json()
        self.assertIs(body["cancel_at_period_end"], False)

    def test_sync_after_cancel_in_portal_shows_canceling(self):
        self.set_light()
        self.subscription = self.light_subscription(cancel_at_period_end=True)
        response = self.request("POST", "/subscription/sync")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(self.subscription_asked, ["sub_portal"])
        # 期限までは使える。解約が決まっていることだけ変わる
        self.assertEqual(body["plan_code"], "light")
        self.assertTrue(body["paid_features_enabled"])
        self.assertIs(body["cancel_at_period_end"], True)
        self.assertIs(self.request("GET", "/subscription").json()["cancel_at_period_end"], True)

    def test_sync_after_undo_cancel_clears_it(self):
        self.set_light()
        self.set_household(cancel_at_period_end=True)
        self.subscription = self.light_subscription(cancel_at_period_end=False)
        body = self.request("POST", "/subscription/sync").json()
        self.assertIs(body["cancel_at_period_end"], False)

    def test_sync_when_subscription_ended_makes_free(self):
        self.set_light()
        self.set_household(cancel_at_period_end=True)
        self.subscription = self.light_subscription(status="canceled")
        body = self.request("POST", "/subscription/sync").json()
        self.assertEqual(body["plan_code"], "free")
        self.assertIs(body["cancel_at_period_end"], False)

    def test_sync_without_subscription_does_not_ask_stripe(self):
        body = self.request("POST", "/subscription/sync").json()
        self.assertEqual(body["plan_code"], "free")
        self.assertEqual(self.subscription_asked, [])

    def test_sync_subscription_stripe_error_is_502_and_keeps_state(self):
        self.set_light()
        self.subscription = stripe.APIConnectionError("secret detail")
        response = self.request("POST", "/subscription/sync")
        self.assertEqual(response.status_code, 502, response.text)
        self.assertNotIn("secret detail", response.text)
        self.assertEqual(self.request("GET", "/subscription").json()["plan_code"], "light")

    # --- POST /v1/billing/subscription/resume(解約の取り消し・12/15) ---
    def test_resume_clears_canceling(self):
        self.set_light()
        self.set_household(cancel_at_period_end=True)
        self.subscription = self.light_subscription(cancel_at_period_end=True)
        response = self.request("POST", "/subscription/resume")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.modified, [("sub_portal", {"cancel_at_period_end": False})])
        body = response.json()
        self.assertEqual(body["plan_code"], "light")
        self.assertIs(body["cancel_at_period_end"], False)

    def test_resume_clears_cancel_at_from_new_api(self):
        # 新しい API で、解約の日時(cancel_at)だけが入っているときは、それを消す
        self.set_light()
        self.set_household(cancel_at_period_end=True)
        self.subscription = self.light_subscription(cancel_at=1_800_000_000)
        self.request("POST", "/subscription/resume")
        self.assertEqual(self.modified, [("sub_portal", {"cancel_at": ""})])

    def test_resume_when_not_canceling_is_409(self):
        self.set_light()
        response = self.request("POST", "/subscription/resume")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "NOT_CANCELING")
        self.assertEqual(self.modified, [])

    def test_resume_stripe_error_is_502_and_keeps_canceling(self):
        self.set_light()
        self.set_household(cancel_at_period_end=True)
        self.subscription = stripe.APIConnectionError("secret detail")
        response = self.request("POST", "/subscription/resume")
        self.assertEqual(response.status_code, 502, response.text)
        self.assertNotIn("secret detail", response.text)
        self.assertIs(self.request("GET", "/subscription").json()["cancel_at_period_end"], True)

    def test_sync_subscription_without_keys_is_503(self):
        self.config = None
        response = self.request("POST", "/subscription/sync")
        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
