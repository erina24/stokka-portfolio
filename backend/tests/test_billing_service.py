"""支払いのあとに戻る画面の URL(APP_BASE_URL)の読み方を確かめる(決済・12/3)。DB はいらない"""

import os
import unittest
from unittest.mock import patch

from services.billing_service import get_app_base_url


class AppBaseUrlTests(unittest.TestCase):
    def read(self, value):
        values = {} if value is None else {"APP_BASE_URL": value}
        with patch.dict(os.environ, values, clear=True):
            return get_app_base_url()

    def test_good_urls(self):
        self.assertEqual(self.read("http://localhost:3002"), "http://localhost:3002")
        # 最後の「/」はとる
        self.assertEqual(self.read("https://example.com/"), "https://example.com")

    def test_missing_or_bad_urls_are_none(self):
        # なし・空・http(s) 以外・パスつき・? つきは受けつけない(変な所へ戻さない)
        for value in (None, "", "  ", "javascript:alert(1)", "ftp://example.com", "http://localhost:3002/plans", "http://localhost:3002?x=1", "localhost:3002"):
            with self.subTest(value=value):
                self.assertIsNone(self.read(value))


if __name__ == "__main__":
    unittest.main()
