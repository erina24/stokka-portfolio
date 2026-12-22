"""共通の判定(有料の機能が使えるか・お試し中か)を確かめる(決済・12/3)。DB はいらない"""

import unittest
from datetime import datetime, timedelta, timezone

from core.entitlement import judge_entitlement

JST = timezone(timedelta(hours=9))
# 登録した日時(お試しの始まり)
START = datetime(2026, 12, 3, 15, 0, tzinfo=JST)


def judge(**overrides):
    values = {
        "plan_code": "free",
        "trial_started_at": START,
        "current_period_end": None,
        "trial_days": 14,
        "now": START,
        "billing_available": True,
    } | overrides
    return judge_entitlement(**values)


class TrialTests(unittest.TestCase):
    # 12/3 15:00 に登録 → 翌日から14日間 → 最後の日は 12/17(23:59:59 まで)
    LAST_MOMENT = datetime(2026, 12, 17, 23, 59, 59, tzinfo=JST)

    def test_just_registered_is_trial_with_14_days_left(self):
        result = judge()
        self.assertTrue(result.is_trial)
        self.assertEqual(result.trial_days_left, 14)
        self.assertEqual(result.trial_ends_at, self.LAST_MOMENT)
        self.assertTrue(result.paid_features_enabled)
        self.assertEqual(result.plan_code, "free")

    def test_days_left_counts_by_date(self):
        # 同じ日のうちは同じ数(登録した日の 23:30 も 14日)
        self.assertEqual(judge(now=datetime(2026, 12, 3, 23, 30, tzinfo=JST)).trial_days_left, 14)
        # 日付が変わったら 1 つへる(登録の時刻より前でも)
        self.assertEqual(judge(now=datetime(2026, 12, 4, 0, 10, tzinfo=JST)).trial_days_left, 13)
        # 最後の日は 0(まだお試し中)
        last_day = judge(now=datetime(2026, 12, 17, 10, 0, tzinfo=JST))
        self.assertTrue(last_day.is_trial)
        self.assertEqual(last_day.trial_days_left, 0)

    def test_trial_lasts_until_end_of_last_day(self):
        # 登録した時刻(15:00)を過ぎても、最後の日の 23:59:59 までは使える
        self.assertTrue(judge(now=datetime(2026, 12, 17, 20, 0, tzinfo=JST)).is_trial)
        self.assertTrue(judge(now=self.LAST_MOMENT).is_trial)
        result = judge(now=datetime(2026, 12, 18, 0, 0, tzinfo=JST))
        self.assertFalse(result.is_trial)
        self.assertEqual(result.trial_days_left, 0)
        self.assertFalse(result.paid_features_enabled)

    def test_last_day_is_counted_in_japan_time(self):
        # UTC で渡しても、日本時間の日付で数える(12/3 23:30 JST = 12/3 14:30 UTC)
        utc_start = datetime(2026, 12, 3, 14, 30, tzinfo=timezone.utc)
        result = judge(trial_started_at=utc_start, now=utc_start)
        self.assertEqual(result.trial_ends_at, self.LAST_MOMENT)
        self.assertEqual(result.trial_days_left, 14)

    def test_trial_days_comes_from_settings(self):
        # 日数は app_settings の値で変わる(7日のときは 12/10 23:59:59 まで)
        self.assertTrue(judge(trial_days=7, now=datetime(2026, 12, 10, 23, 0, tzinfo=JST)).is_trial)
        self.assertFalse(judge(trial_days=7, now=datetime(2026, 12, 11, 0, 0, tzinfo=JST)).is_trial)

    def test_zero_trial_days_means_no_trial(self):
        result = judge(trial_days=0)
        self.assertFalse(result.is_trial)
        self.assertEqual(result.trial_days_left, 0)
        self.assertFalse(result.paid_features_enabled)


class PaidPlanTests(unittest.TestCase):
    AFTER_TRIAL = START + timedelta(days=30)

    def test_light_before_period_end_can_use_paid_features(self):
        end = self.AFTER_TRIAL + timedelta(days=10)
        result = judge(plan_code="light", current_period_end=end, now=self.AFTER_TRIAL)
        self.assertTrue(result.paid_features_enabled)
        self.assertEqual(result.plan_code, "light")
        self.assertEqual(result.current_period_end, end)
        self.assertFalse(result.is_trial)

    def test_light_after_period_end_is_shown_as_free(self):
        # 解約して期限が過ぎた → 無料と同じ
        end = self.AFTER_TRIAL - timedelta(seconds=1)
        result = judge(plan_code="light", current_period_end=end, now=self.AFTER_TRIAL)
        self.assertFalse(result.paid_features_enabled)
        self.assertEqual(result.plan_code, "free")
        self.assertIsNone(result.current_period_end)

    def test_light_without_period_end_cannot_use_paid_features(self):
        # 期限が入っていない=支払いを確かめられていない → 使えない(12/3 ゆりさんの相談)
        result = judge(plan_code="light", current_period_end=None, now=self.AFTER_TRIAL)
        self.assertFalse(result.paid_features_enabled)
        self.assertEqual(result.plan_code, "free")

    def test_free_after_trial_cannot_use_paid_features(self):
        result = judge(now=self.AFTER_TRIAL)
        self.assertFalse(result.paid_features_enabled)
        self.assertEqual(result.plan_code, "free")
        self.assertFalse(result.is_trial)

    def test_light_during_trial_is_both(self):
        # お試し中に有料にした人:両方 True
        result = judge(plan_code="light", current_period_end=START + timedelta(days=31), now=START + timedelta(days=1))
        self.assertTrue(result.is_trial)
        self.assertTrue(result.paid_features_enabled)


class InputTests(unittest.TestCase):
    def test_naive_datetime_is_rejected(self):
        with self.assertRaises(ValueError):
            judge(now=datetime(2026, 12, 3, 15, 0))
        with self.assertRaises(ValueError):
            judge(current_period_end=datetime(2026, 12, 31))

    def test_negative_trial_days_is_rejected(self):
        with self.assertRaises(ValueError):
            judge(trial_days=-1)

    def test_billing_available_is_passed_through(self):
        self.assertFalse(judge(billing_available=False).billing_available)


if __name__ == "__main__":
    unittest.main()
