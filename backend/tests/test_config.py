"""必須設定の未入力を、値を表示せずに検出する。"""

import os
import unittest
from unittest.mock import patch

from config import require_env


class ConfigTests(unittest.TestCase):
    def test_required_value_is_read(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://example/db"}, clear=True):
            self.assertEqual(require_env("DATABASE_URL"), "postgresql://example/db")

    def test_missing_or_blank_value_is_rejected(self):
        for values in ({}, {"DATABASE_URL": ""}, {"DATABASE_URL": "  "}):
            with self.subTest(values=values), patch.dict(os.environ, values, clear=True):
                with self.assertRaisesRegex(RuntimeError, "DATABASE_URL.*設定"):
                    require_env("DATABASE_URL")

    def test_error_does_not_include_other_settings(self):
        with patch.dict(os.environ, {"UNRELATED_SECRET": "test-only-sensitive-value"}, clear=True):
            with self.assertRaises(RuntimeError) as caught:
                require_env("DATABASE_URL")
            self.assertNotIn("test-only-sensitive-value", str(caught.exception))
