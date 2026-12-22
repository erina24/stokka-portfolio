"""Deterministic monotonic budgets; no SQL, secrets or wall-clock dependence."""

import unittest
from unittest import mock

from core.meal_deadline import MealDeadline, MealWorkCancelled


class MealDeadlineTests(unittest.TestCase):
    def test_child_cannot_extend_parent_and_wall_clock_has_no_effect(self):
        now = [100.0]
        parent = MealDeadline(5, clock=lambda: now[0])
        child = parent.child(10)
        self.assertEqual(child.ends_at, 105)
        with mock.patch("time.time", return_value=-100000):
            now[0] = 104
            self.assertEqual(child.remaining(), 1)
            now[0] = 105
            with self.assertRaises(TimeoutError):
                child.check()

    def test_parent_cancel_propagates_but_child_cancel_is_local(self):
        parent = MealDeadline(10)
        first, second = parent.child(2), parent.child(3)
        first.cancel()
        with self.assertRaises(MealWorkCancelled):
            first.check()
        second.check()
        parent.cancel()
        with self.assertRaises(MealWorkCancelled):
            second.check()

    def test_expired_budget_does_not_start_new_child(self):
        now = [0]
        budget = MealDeadline(1, clock=lambda: now[0])
        now[0] = 1
        with self.assertRaises(TimeoutError):
            budget.child(10)
