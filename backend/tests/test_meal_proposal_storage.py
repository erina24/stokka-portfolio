"""Internal persistence inputs, not a new public JSON/authorization contract."""

from datetime import datetime, timezone
from decimal import Decimal
import unittest

from pydantic import ValidationError

from schemas.meal_proposals import MealAlternativeToSave, MealItemToSave, MealProposalToSave


SLOTS = tuple((day, meal) for day in range(1, 4) for meal in ("breakfast", "lunch", "dinner"))


def item(**changes):
    return MealItemToSave(**(dict(recipe_id="1", servings=Decimal("4.4"), rank=1) | changes))


def proposal(**changes):
    return MealProposalToSave(**(dict(kind="today", mode="normal", status="success", items=(item(),)) | changes))


def three_days(count=9, **changes):
    return proposal(**(dict(
        kind="three_days", status="success" if count == 9 else "partial" if count else "not_found",
        items=tuple(item(rank=None, day=d, meal=m) for d, m in SLOTS[:count]),
        unfilled_slots=tuple(dict(day=d, meal=m, reason_code="INSUFFICIENT_STOCK") for d, m in SLOTS[count:]),
    ) | changes))


class MealProposalStorageInputTests(unittest.TestCase):
    def test_today_keeps_all_candidates_and_repeated_recipe_ids(self):
        data = proposal(items=(item(rank=3), item(rank=1), item(rank=2)))
        self.assertEqual(len(data.items), 3)
        self.assertEqual(data.items[0].recipe_id, "1")

    def test_three_days_success_partial_and_not_found(self):
        for count in (0, 1, 7, 8, 9):
            with self.subTest(count=count):
                data = three_days(count)
                self.assertEqual(len(data.items) + len(data.unfilled_slots), 9)

    def test_rank_slot_and_kind_must_agree(self):
        invalid_items = [dict(rank=None), dict(day=1, meal="breakfast"), dict(rank=None, day=1),
                         dict(rank=None, meal="lunch"), dict(rank=0), dict(rank=4),
                         dict(rank=None, day=4, meal="breakfast"), dict(rank=None, day=1, meal="snack")]
        for values in invalid_items:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                item(**values)
        with self.assertRaises(ValidationError):
            proposal(items=(item(rank=None, day=1, meal="breakfast"),))
        with self.assertRaises(ValidationError):
            three_days(1, items=(item(),))

    def test_duplicate_ranks_or_slots_and_excess_candidates_are_rejected(self):
        with self.assertRaises(ValidationError):
            proposal(items=(item(), item()))
        with self.assertRaises(ValidationError):
            proposal(items=tuple(item() for _ in range(4)))
        with self.assertRaises(ValidationError):
            three_days(2, items=(item(rank=None, day=1, meal="breakfast"),) * 2)

    def test_unfilled_slots_must_cover_missing_slots_without_overlap(self):
        for changes in (
            dict(unfilled_slots=()),
            dict(unfilled_slots=tuple(dict(day=1, meal="breakfast", reason_code="INSUFFICIENT_STOCK")
                                     for _ in range(8))),
            dict(unfilled_slots=tuple(dict(day=d, meal=m, reason_code="INSUFFICIENT_STOCK")
                                     for d, m in SLOTS[:8])),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                three_days(1, **changes)
        with self.assertRaises(ValidationError):
            proposal(unfilled_slots=(dict(day=1, meal="breakfast", reason_code="NO_RECIPE"),))

    def test_status_and_number_of_items_are_consistent(self):
        for values in (dict(status="not_found"), dict(items=()), dict(status="validation_failed")):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                proposal(**values)
        for count, status in ((0, "partial"), (1, "success"), (9, "partial")):
            with self.subTest(count=count, status=status), self.assertRaises(ValidationError):
                three_days(count, status=status)
        self.assertEqual(proposal(status="not_found", items=()).items, ())

    def test_servings_are_exact_decimal_not_rounded_to_numeric_4_1(self):
        for amount in (Decimal("0.1"), Decimal("4.4"), Decimal("999.9"), Decimal("4.40")):
            self.assertEqual(item(servings=amount).servings, amount)
        for amount in (Decimal("0"), Decimal("-1"), Decimal("1000"), Decimal("4.41"),
                       Decimal("NaN"), Decimal("Infinity"), 4.4, 4, "4.4", True, None):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                item(servings=amount)

    def test_ids_are_strings_within_db_range(self):
        self.assertEqual(item(recipe_id="9223372036854775807").recipe_id, "9223372036854775807")
        for recipe_id in (1, True, "", "0", "-1", " 1", "1.0", "R001", "１", "9223372036854775808"):
            with self.subTest(recipe_id=recipe_id), self.assertRaises(ValidationError):
                item(recipe_id=recipe_id)

    def test_alternative_members_and_db_lengths(self):
        values = dict(recipe_id="2", servings=Decimal("0.8"), display_reason="カレーが苦手な人はこちら",
                      member_ids=("1",))
        self.assertEqual(MealAlternativeToSave(**values).member_ids, ("1",))
        for changes in (dict(member_ids=()), dict(member_ids=("1", "1")), dict(member_ids=(1,)),
                        dict(servings=Decimal("0.81")), dict(display_reason="a" * 51)):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                MealAlternativeToSave(**(values | changes))
        with self.assertRaises(ValidationError):
            item(reason="a" * 101)
        with self.assertRaises(ValidationError):
            proposal(message="a" * 201)

    def test_reason_codes_are_preserved_without_inventing_a_fixed_enum(self):
        data = three_days(8, unfilled_slots=(dict(day=3, meal="dinner", reason_code="FUTURE_REASON"),))
        self.assertEqual(data.unfilled_slots[0].reason_code, "FUTURE_REASON")
        for code in ("", "lower", "BAD-REASON", "BAD1", "X" * 31):
            with self.subTest(code=code), self.assertRaises(ValidationError):
                three_days(8, unfilled_slots=(dict(day=3, meal="dinner", reason_code=code),))

    def test_water_and_expiry_do_not_apply_unagreed_conversion_or_lifetime(self):
        self.assertIsNone(proposal().cooking_water_ml)
        self.assertIsNone(proposal().expires_at)
        at = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(proposal(expires_at=at, cooking_water_ml=0).expires_at, at)
        self.assertEqual(proposal(cooking_water_ml=2147483647).cooking_water_ml, 2147483647)
        for value in (Decimal("1.4"), Decimal("2"), 1.4, "2", -1, True, 2147483648):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                proposal(cooking_water_ml=value)
        with self.assertRaises(ValidationError):
            proposal(expires_at=datetime(2027, 1, 1))

    def test_unknown_payload_cannot_smuggle_household_or_decimal_stock_uses(self):
        for values in (dict(household_id="1"), dict(stock_uses=()), dict(requested_meals=9), dict(planned_meals=1)):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                proposal(**values)
        with self.assertRaises(ValidationError):
            item(stock_uses=(dict(quantity=Decimal("1.4")),))


if __name__ == "__main__":
    unittest.main()
