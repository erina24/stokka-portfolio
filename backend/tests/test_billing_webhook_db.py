"""POST /v1/billing/webhook を、本物の DB(PostgreSQL)で確かめる(#40)。本物の Stripe は使わない。

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く(開発用の DB は使わない)。
署名は、テストの中で作った意味のない秘密の文字で計算する(本物の鍵ではない)。
"""

import json
import os
import unittest
from datetime import UTC, datetime
from unittest import mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.billing_config import BillingConfig
from core.errors import register_error_handlers
from tests.test_billing_webhook import FAKE_SECRET, sign

with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused"}):
    from routers import billing_webhook

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
CONFIG = BillingConfig(secret_key="sk_test_" + "dummy-not-a-real-key", webhook_secret=FAKE_SECRET)
PRICE = "price_" + "dummy-light"
PERIOD_END = 1_900_000_000


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class BillingWebhookDatabaseTests(unittest.TestCase):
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

        self.prefix = uuid4().hex[:8]
        with Session(self.engine) as db:
            account, _ = SqlAccountRepository(db).create_if_absent("webhook-" + self.prefix, None)
        self.household_id = account.household_id
        # ライトの値段の ID は、テストのあいだだけ入れて、あとで元にもどす
        with Session(self.engine) as db, db.begin():
            light = db.get(Plan, "light")
            self.original_price = light.stripe_price_id
            light.stripe_price_id = PRICE

        self.config = CONFIG

        def get_test_db():
            with Session(self.engine) as db:
                yield db

        app = FastAPI()
        register_error_handlers(app)
        app.include_router(billing_webhook.router)
        app.dependency_overrides[billing_webhook.get_db] = get_test_db
        app.dependency_overrides[billing_webhook.get_webhook_config] = lambda: self.config
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import Household, Plan, StripeWebhookEvent

        with Session(self.engine) as db, db.begin():
            db.get(Plan, "light").stripe_price_id = self.original_price
            db.execute(delete(Household).where(Household.id == self.household_id))
            db.execute(delete(StripeWebhookEvent).where(StripeWebhookEvent.stripe_event_id.like(f"evt_{self.prefix}%")))
        self.client.close()

    # --- 通知を作って送る ---
    def send(self, name: str, event_type: str, obj: dict, signature: str | None = None):
        body = json.dumps({"id": f"evt_{self.prefix}_{name}", "type": event_type, "data": {"object": obj}}).encode()
        headers = {"Stripe-Signature": signature or sign(body), "Content-Type": "application/json"}
        return self.client.post("/v1/billing/webhook", content=body, headers=headers)

    def subscription(self, status="active", sub="sub_1", price=PRICE, period_end=PERIOD_END):
        item = {"price": {"id": price}, "current_period_end": period_end}
        return {
            "id": sub,
            "customer": "cus_1",
            "status": status,
            "metadata": {"household_id": str(self.household_id)},
            "items": {"data": [item]},
        }

    def household(self):
        from sqlalchemy.orm import Session

        from models import Household

        with Session(self.engine) as db:
            h = db.get(Household, self.household_id)
            return h.plan_code, h.current_period_end, h.stripe_customer_id, h.stripe_subscription_id

    def checkout(self):
        obj = {"client_reference_id": str(self.household_id), "customer": "cus_1", "subscription": "sub_1"}
        return self.send("checkout", "checkout.session.completed", obj)

    # --- テスト ---
    def test_checkout_then_subscription_makes_light_with_period_end(self):
        self.assertEqual(self.checkout().status_code, 200)
        self.assertEqual(self.household(), ("free", None, "cus_1", "sub_1"))
        response = self.send("created", "customer.subscription.created", self.subscription())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"received": True})
        self.assertEqual(self.household(), ("light", datetime.fromtimestamp(PERIOD_END, tz=UTC), "cus_1", "sub_1"))

    def test_same_event_is_processed_once(self):
        self.send("created", "customer.subscription.created", self.subscription())
        self.send("deleted", "customer.subscription.deleted", self.subscription())
        # 前と同じ通知(created)がもう一度来ても、ライトにもどさない
        response = self.send("created", "customer.subscription.created", self.subscription())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.household()[0], "free")

    def test_deleted_or_ended_makes_free(self):
        for name, event_type, status in (
            ("del", "customer.subscription.deleted", "canceled"),
            ("unpaid", "customer.subscription.updated", "unpaid"),
        ):
            with self.subTest(name=name):
                self.send(f"{name}_on", "customer.subscription.created", self.subscription())
                self.send(name, event_type, self.subscription(status=status))
                self.assertEqual(self.household()[:2], ("free", None))

    def test_resubscribe_after_deleted_even_if_new_subscription_comes_first(self):
        # 解約で契約の番号を消すので、新しい契約の通知が「支払い完了」より先に来ても受けとれる(#100 ぱんさんの指摘①)
        self.checkout()
        self.send("created", "customer.subscription.created", self.subscription())
        self.send("deleted", "customer.subscription.deleted", self.subscription())
        self.assertEqual(self.household()[3], None)
        self.send("new", "customer.subscription.created", self.subscription(sub="sub_2"))
        self.assertEqual(self.household()[0], "light")
        self.assertEqual(self.household()[3], "sub_2")

    def test_past_due_keeps_plan(self):
        self.send("created", "customer.subscription.created", self.subscription())
        self.send("past_due", "customer.subscription.updated", self.subscription(status="past_due"))
        self.assertEqual(self.household()[0], "light")

    def test_unknown_price_or_no_period_does_not_make_light(self):
        self.send("price", "customer.subscription.created", self.subscription(price="price_unknown"))
        self.send("period", "customer.subscription.updated", self.subscription(period_end=None))
        self.assertEqual(self.household()[:2], ("free", None))

    def test_old_subscription_event_is_ignored(self):
        self.checkout()
        self.send("created", "customer.subscription.created", self.subscription())
        self.send("old", "customer.subscription.deleted", self.subscription(sub="sub_old"))
        self.assertEqual(self.household()[0], "light")

    def test_bad_signature_is_400_and_not_configured_is_503(self):
        response = self.send("bad", "customer.subscription.created", self.subscription(), signature="t=1,v1=bad")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "WEBHOOK_SIGNATURE_INVALID")
        self.config = None
        response = self.send("off", "customer.subscription.created", self.subscription())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "BILLING_NOT_CONFIGURED")
        self.assertEqual(self.household()[0], "free")


if __name__ == "__main__":
    unittest.main()
