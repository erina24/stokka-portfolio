"""Delegation tokens: synthetic keys only, no Firebase or database."""

import unittest
from unittest import mock

from core.meal_context import ContextError, issue_context, verify_context


class MealContextTests(unittest.TestCase):
    def issue(self, **changes):
        values = dict(uid="synthetic-user", household_id=7, mode="no_fire", key="test-signing-key",
                      ttl_seconds=220, now=1000)
        return issue_context(**(values | changes))

    def test_roundtrip_and_scoped_claims(self):
        token = self.issue()
        claims = verify_context(token, key="test-signing-key", now=1001)
        self.assertEqual((claims.uid, claims.household_id, claims.mode), ("synthetic-user", 7, "no_fire"))
        self.assertEqual(claims.expires_at, 1220)

    def test_tampering_wrong_key_missing_expired_and_future_are_rejected(self):
        token = self.issue()
        for value, key, now in ((token + "x", "test-signing-key", 1001),
                                (token, "other-key", 1001), ("", "test-signing-key", 1001),
                                (token, "test-signing-key", 1220), (token, "test-signing-key", 999)):
            with self.subTest(now=now, key=key), self.assertRaises(ContextError):
                verify_context(value, key=key, now=now)

    def test_tokens_are_unique_and_do_not_accept_client_scope_types(self):
        self.assertNotEqual(self.issue(), self.issue())
        for value in (0, -1, True, "7", 9223372036854775808):
            with self.subTest(value=value), self.assertRaises(ContextError):
                self.issue(household_id=value)

    def test_default_clock_is_used_without_logging_token(self):
        with mock.patch("core.meal_context.time.time", return_value=1000):
            claims = verify_context(self.issue(), key="test-signing-key")
        self.assertEqual(claims.household_id, 7)
