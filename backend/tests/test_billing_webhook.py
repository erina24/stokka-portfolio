"""Stripe の通知(webhook):署名の確認と、中身の読みとり(#40)

署名は、テストの中で作った意味のない秘密の文字で計算します(本物の鍵ではありません)。
"""

import hashlib
import hmac
import json
import time
import unittest

from core.billing_config import BillingConfig
from core.billing_webhook import WebhookError, read_subscription_change, verify_webhook

FAKE_SECRET = "whsec_" + "dummy-not-a-real-secret"
CONFIG = BillingConfig(secret_key="sk_test_" + "dummy-not-a-real-key", webhook_secret=FAKE_SECRET)


def sign(payload: bytes, secret: str = FAKE_SECRET, timestamp: int | None = None) -> str:
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def payload(event: dict) -> bytes:
    return json.dumps(event).encode()


EVENT = {"id": "evt_test_1", "type": "customer.subscription.updated", "data": {"object": {}}}


class VerifyWebhookTests(unittest.TestCase):
    def test_valid_signature_returns_event(self):
        body = payload(EVENT)
        self.assertEqual(verify_webhook(body, sign(body), CONFIG)["id"], "evt_test_1")

    def test_not_configured(self):
        body = payload(EVENT)
        for config in (None, BillingConfig(secret_key=CONFIG.secret_key, webhook_secret=None)):
            with self.subTest(config=config), self.assertRaises(WebhookError) as caught:
                verify_webhook(body, sign(body), config)
            self.assertEqual(caught.exception.code, "BILLING_NOT_CONFIGURED")

    def test_bad_signatures_are_rejected(self):
        body = payload(EVENT)
        cases = {
            "missing": None,
            "wrong secret": sign(body, secret="whsec_other-dummy"),
            "too old": sign(body, timestamp=int(time.time()) - 3600),
            "changed body": sign(payload(EVENT | {"id": "evt_other"})),
        }
        for label, signature in cases.items():
            with self.subTest(label), self.assertRaises(WebhookError) as caught:
                verify_webhook(body, signature, CONFIG)
            self.assertEqual(caught.exception.code, "WEBHOOK_SIGNATURE_INVALID")
            self.assertNotIn(FAKE_SECRET, str(caught.exception))

    def test_bad_payloads_are_rejected(self):
        for body in (b"not json", json.dumps(["x"]).encode(), payload({"type": "x"})):
            with self.subTest(body=body[:10]), self.assertRaises(WebhookError) as caught:
                verify_webhook(body, sign(body), CONFIG)
            self.assertEqual(caught.exception.code, "WEBHOOK_PAYLOAD_INVALID")


class ReadSubscriptionChangeTests(unittest.TestCase):
    def test_checkout_completed(self):
        change = read_subscription_change({
            "id": "evt_1", "type": "checkout.session.completed",
            "data": {"object": {"client_reference_id": "12", "customer": "cus_x", "subscription": "sub_x",
                                "payment_status": "paid"}},
        })
        self.assertEqual((change.household_id, change.customer_id, change.subscription_id, change.status),
                         (12, "cus_x", "sub_x", "active"))

    def test_subscription_updated_and_deleted(self):
        obj = {"id": "sub_x", "customer": "cus_x", "status": "active", "metadata": {"household_id": "12"},
               "items": {"data": [{"price": {"id": "price_light"}}]}}
        updated = read_subscription_change({"id": "evt_2", "type": "customer.subscription.updated",
                                            "data": {"object": obj}})
        self.assertEqual((updated.household_id, updated.price_id, updated.status), (12, "price_light", "active"))
        deleted = read_subscription_change({"id": "evt_3", "type": "customer.subscription.deleted",
                                            "data": {"object": obj}})
        self.assertEqual(deleted.status, "canceled")

    def test_bad_household_id_is_none(self):
        for value in ("abc", "0", "-1", 12, None):
            with self.subTest(value=value):
                change = read_subscription_change({"id": "evt_4", "type": "checkout.session.completed",
                                                   "data": {"object": {"client_reference_id": value}}})
                self.assertIsNone(change.household_id)

    def test_other_events_are_ignored(self):
        self.assertIsNone(read_subscription_change({"id": "evt_5", "type": "invoice.paid", "data": {"object": {}}}))


if __name__ == "__main__":
    unittest.main()


class PeriodEndTests(unittest.TestCase):
    """期限の日時(current_period_end)の読みとり。新しい API では明細(items)の方に入る"""

    def change(self, obj: dict, event_type: str = "customer.subscription.updated"):
        return read_subscription_change({"id": "evt_p", "type": event_type, "data": {"object": obj}})

    def test_period_end_on_subscription(self):
        result = self.change({"id": "sub_1", "status": "active", "current_period_end": 1_800_000_000})
        self.assertEqual(int(result.current_period_end.timestamp()), 1_800_000_000)

    def test_period_end_on_item(self):
        item = {"price": {"id": "price_light"}, "current_period_end": 1_800_000_000}
        result = self.change({"id": "sub_1", "status": "active", "items": {"data": [item]}})
        self.assertEqual(int(result.current_period_end.timestamp()), 1_800_000_000)
        self.assertEqual(result.price_id, "price_light")

    def test_missing_or_bad_period_end_is_none(self):
        for value in (None, 0, -1, "1800000000", True):
            with self.subTest(value=value):
                self.assertIsNone(self.change({"id": "sub_1", "current_period_end": value}).current_period_end)

    def test_cancel_scheduled_is_read(self):
        # ポータルで「請求期間の終了時」に解約したとき(#40)。新しい API の cancel_at だけでも true にする
        for obj, expected in (
            ({"id": "sub_1", "status": "active", "cancel_at_period_end": True}, True),
            ({"id": "sub_1", "status": "active", "cancel_at": 1_800_000_000}, True),
            ({"id": "sub_1", "status": "active", "cancel_at_period_end": False, "cancel_at": None}, False),
            ({"id": "sub_1", "status": "active"}, False),
            ({"id": "sub_1", "status": "active", "cancel_at_period_end": "true", "cancel_at": True}, False),
        ):
            with self.subTest(obj=obj):
                self.assertIs(self.change(obj).cancel_at_period_end, expected)

    def test_subscription_created_is_handled(self):
        result = self.change({"id": "sub_1", "status": "active"}, "customer.subscription.created")
        self.assertEqual(result.event_type, "customer.subscription.created")
