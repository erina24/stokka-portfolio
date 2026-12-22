"""決済(Stripe)の設定:鍵がなくても動く・本番の鍵を受けつけない・鍵の値を表示しない(#40)

テストで使う鍵は、形だけまねた、意味のない文字です(本物の鍵ではありません)。
"""

import os
import unittest
from unittest.mock import patch

from core.billing_config import get_billing_config

FAKE_TEST_KEY = "sk_test_" + "dummy-not-a-real-key"
FAKE_LIVE_KEY = "sk_live_" + "dummy-not-a-real-key"
FAKE_WEBHOOK_SECRET = "whsec_" + "dummy-not-a-real-secret"


class BillingConfigTests(unittest.TestCase):
    def test_missing_or_blank_key_means_billing_is_off(self):
        for values in ({}, {"STRIPE_SECRET_KEY": ""}, {"STRIPE_SECRET_KEY": "  "}):
            with self.subTest(values=values), patch.dict(os.environ, values, clear=True):
                self.assertIsNone(get_billing_config())

    def test_test_mode_key_is_read(self):
        values = {"STRIPE_SECRET_KEY": FAKE_TEST_KEY, "STRIPE_WEBHOOK_SECRET": FAKE_WEBHOOK_SECRET}
        with patch.dict(os.environ, values, clear=True):
            config = get_billing_config()
        self.assertIsNotNone(config)
        self.assertEqual(config.secret_key, FAKE_TEST_KEY)
        self.assertTrue(config.webhook_enabled)

    def test_webhook_secret_is_optional(self):
        with patch.dict(os.environ, {"STRIPE_SECRET_KEY": FAKE_TEST_KEY}, clear=True):
            config = get_billing_config()
        self.assertIsNone(config.webhook_secret)
        self.assertFalse(config.webhook_enabled)

    def test_live_or_unknown_key_is_rejected_without_showing_it(self):
        for key in (FAKE_LIVE_KEY, "not-a-stripe-key-dummy"):
            with self.subTest(key=key[:8]), patch.dict(os.environ, {"STRIPE_SECRET_KEY": key}, clear=True):
                with self.assertRaises(RuntimeError) as caught:
                    get_billing_config()
                self.assertNotIn(key, str(caught.exception))

    def test_repr_does_not_show_secrets(self):
        values = {"STRIPE_SECRET_KEY": FAKE_TEST_KEY, "STRIPE_WEBHOOK_SECRET": FAKE_WEBHOOK_SECRET}
        with patch.dict(os.environ, values, clear=True):
            text = repr(get_billing_config())
        self.assertNotIn(FAKE_TEST_KEY, text)
        self.assertNotIn(FAKE_WEBHOOK_SECRET, text)


if __name__ == "__main__":
    unittest.main()
