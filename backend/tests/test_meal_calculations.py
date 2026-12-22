"""Issue #20 calculation foundations; no AI, database or public JSON contract."""

from decimal import Decimal, localcontext
import unittest

from services.meal_calculations import (
    calculate_required_amount,
    calculate_shortage,
    calculate_stock_content,
    sum_amounts,
    total_portions,
    three_day_water_reference_ml,
)


class MealQuantityCalculationTests(unittest.TestCase):
    def test_family_portions_are_summed_without_float_error(self):
        portions = [Decimal("1.0"), Decimal("1.0"), *[Decimal("0.8")] * 3, Decimal("0.0")]
        self.assertEqual(total_portions(iter(portions)), Decimal("4.4"))
        self.assertEqual(portions[-1], Decimal("0.0"))

    def test_portions_come_from_the_caller_instead_of_a_second_age_master(self):
        self.assertEqual(total_portions([Decimal("0.7"), Decimal("0.7")]), Decimal("1.4"))

    def test_empty_portion_list_and_zero_portions(self):
        self.assertEqual(total_portions([]), Decimal("0"))
        self.assertEqual(total_portions([Decimal("0.0")]), Decimal("0"))

    def test_required_amount_and_sauce_shortage_are_exact(self):
        required = calculate_required_amount(Decimal("1"), Decimal("4.4"))
        self.assertEqual(required, Decimal("4.4"))
        self.assertEqual(calculate_shortage(required, Decimal("3")), Decimal("1.4"))

    def test_fractional_ingredient_amount_is_not_rounded(self):
        self.assertEqual(calculate_required_amount(Decimal("0.01"), Decimal("0.8")), Decimal("0.008"))

    def test_required_amount_can_be_known_zero(self):
        self.assertEqual(calculate_required_amount(Decimal("0"), Decimal("4.4")), Decimal("0"))
        self.assertEqual(calculate_required_amount(Decimal("100"), Decimal("0")), Decimal("0"))

    def test_undefined_recipe_amount_stays_unknown(self):
        for portions in (Decimal("4.4"), Decimal("0")):
            with self.subTest(portions=portions):
                self.assertIsNone(calculate_required_amount(None, portions))

    def test_count_stock_uses_registered_content_without_guessing(self):
        self.assertEqual(calculate_stock_content(10, Decimal("2000")), Decimal("20000"))
        self.assertEqual(calculate_stock_content(3, Decimal("70.12")), Decimal("210.36"))

    def test_stock_content_at_upper_limits_with_default_precision(self):
        with localcontext() as context:
            context.prec = 28
            self.assertEqual(calculate_stock_content(999, Decimal("999999.99")), Decimal("998999990.01"))

    def test_zero_count_is_distinct_from_unknown_capacity(self):
        self.assertEqual(calculate_stock_content(0, Decimal("2000")), Decimal("0"))
        self.assertIsNone(calculate_stock_content(10, None))
        self.assertIsNone(calculate_stock_content(0, None))

    def test_known_amounts_are_summed_including_zero_and_empty(self):
        self.assertEqual(sum_amounts([Decimal("0.1"), Decimal("0.2"), Decimal("0")]), Decimal("0.3"))
        self.assertEqual(sum_amounts([]), Decimal("0"))

    def test_one_unknown_amount_makes_the_total_unknown(self):
        for values in ([None], [Decimal("20000"), None], [None, Decimal("20000")]):
            with self.subTest(values=values):
                self.assertIsNone(sum_amounts(iter(values)))

    def test_shortage_is_zero_when_stock_is_equal_or_greater(self):
        for available in (Decimal("4.4"), Decimal("5")):
            with self.subTest(available=available):
                self.assertEqual(calculate_shortage(Decimal("4.4"), available), Decimal("0"))

    def test_shortage_with_no_stock_or_zero_requirement(self):
        self.assertEqual(calculate_shortage(Decimal("4.4"), Decimal("0")), Decimal("4.4"))
        self.assertEqual(calculate_shortage(Decimal("0"), Decimal("3")), Decimal("0"))

    def test_unknown_required_or_available_amount_does_not_become_zero(self):
        for required, available in ((None, Decimal("3")), (Decimal("4.4"), None), (None, None),
                                    (Decimal("0"), None)):
            with self.subTest(required=required, available=available):
                self.assertIsNone(calculate_shortage(required, available))

    def test_invalid_decimal_values_are_rejected(self):
        for value in (Decimal("-1"), Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")):
            operations = (
                lambda: total_portions([value]),
                lambda: calculate_required_amount(value, Decimal("1")),
                lambda: calculate_required_amount(Decimal("1"), value),
                lambda: calculate_stock_content(1, value),
                lambda: sum_amounts([value]),
                lambda: calculate_shortage(value, Decimal("1")),
                lambda: calculate_shortage(Decimal("1"), value),
            )
            for index, operation in enumerate(operations):
                with self.subTest(value=value, operation=index), self.assertRaises(ValueError):
                    operation()

    def test_amount_inputs_are_not_silently_coerced(self):
        for value in (0.1, "0.1", True, 1):
            operations = (
                lambda: total_portions([value]),
                lambda: calculate_required_amount(value, Decimal("1")),
                lambda: calculate_required_amount(Decimal("1"), value),
                lambda: calculate_stock_content(1, value),
                lambda: sum_amounts([value]),
                lambda: calculate_shortage(value, Decimal("1")),
                lambda: calculate_shortage(Decimal("1"), value),
            )
            for index, operation in enumerate(operations):
                with self.subTest(value=value, operation=index), self.assertRaises(TypeError):
                    operation()

    def test_missing_portion_is_not_a_zero_portion(self):
        with self.assertRaises(TypeError):
            total_portions([None])

    def test_unknown_does_not_hide_invalid_amounts(self):
        with self.assertRaises(ValueError):
            sum_amounts([None, Decimal("-1")])
        with self.assertRaises(ValueError):
            calculate_shortage(None, Decimal("-1"))

    def test_counts_are_nonnegative_integers_without_coercion(self):
        for value in (-1, 1.5, "1", None, True):
            error = ValueError if value == -1 else TypeError
            with self.subTest(value=value), self.assertRaises(error):
                calculate_stock_content(value, Decimal("2000"))


class WaterCalculationTests(unittest.TestCase):
    def test_reference_uses_real_people_including_infants(self):
        # Two adults + three children + one infant: food 4.4 portions, water six people.
        self.assertEqual(three_day_water_reference_ml(6), Decimal("54000"))

    def test_reference_boundaries(self):
        for people, expected in ((0, "0"), (1, "9000"), (5, "45000")):
            with self.subTest(people=people):
                self.assertEqual(three_day_water_reference_ml(people), Decimal(expected))

    def test_cooking_water_is_an_independent_total_not_added_to_reference(self):
        cooking = sum_amounts(calculate_required_amount(Decimal("250"), Decimal("4.4")) for _ in range(9))
        reference = three_day_water_reference_ml(5)
        available = calculate_stock_content(10, Decimal("2000"))
        self.assertEqual(cooking, Decimal("9900"))
        self.assertEqual(reference, Decimal("45000"))
        self.assertEqual(calculate_shortage(reference, available), Decimal("25000"))
        self.assertEqual(calculate_shortage(cooking, available), Decimal("0"))

    def test_unknown_water_capacity_keeps_total_and_shortage_unknown(self):
        available = sum_amounts([calculate_stock_content(10, Decimal("2000")), calculate_stock_content(2, None)])
        self.assertIsNone(available)
        self.assertIsNone(calculate_shortage(three_day_water_reference_ml(5), available))

    def test_confirmed_empty_water_stock_has_a_known_shortage(self):
        self.assertEqual(calculate_shortage(three_day_water_reference_ml(5), sum_amounts([])), Decimal("45000"))

    def test_unknown_cooking_water_is_not_substituted_with_zero(self):
        self.assertIsNone(sum_amounts([Decimal("100"), None]))
        self.assertEqual(three_day_water_reference_ml(5), Decimal("45000"))

    def test_real_people_must_be_nonnegative_integers(self):
        for value in (-1, Decimal("4.4"), 4.4, "5", True, None):
            error = ValueError if value == -1 else TypeError
            with self.subTest(value=value), self.assertRaises(error):
                three_day_water_reference_ml(value)


if __name__ == "__main__":
    unittest.main()
