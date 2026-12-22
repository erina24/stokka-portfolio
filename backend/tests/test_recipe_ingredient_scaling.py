"""DB-free recipe amounts, cooking water and integration with calculation foundations."""

from decimal import Context, Decimal, Inexact, ROUND_HALF_EVEN, ROUND_UP, getcontext, localcontext
import unittest

from services.meal_calculations import calculate_shortage, sum_amounts, three_day_water_reference_ml, total_portions
from services.recipe_ingredient_scaling import scale_recipe_cooking_water_ml, scale_recipe_ingredient_amount


class RecipeIngredientScalingTests(unittest.TestCase):
    def test_registered_amount_is_for_the_registered_servings(self):
        result = scale_recipe_ingredient_amount(Decimal("200"), 2, Decimal("4.4"))
        self.assertEqual(result, Decimal("440"))
        self.assertIsInstance(result, Decimal)

    def test_one_registered_serving_uses_the_target_portions(self):
        self.assertEqual(
            scale_recipe_ingredient_amount(Decimal("1"), 1, Decimal("4.4")), Decimal("4.4"),
        )

    def test_equal_registered_and_target_servings_preserve_amount(self):
        self.assertEqual(
            scale_recipe_ingredient_amount(Decimal("125.50"), 3, Decimal("3")), Decimal("125.50"),
        )

    def test_smaller_target_portions_scale_down(self):
        self.assertEqual(
            scale_recipe_ingredient_amount(Decimal("160"), 2, Decimal("0.8")), Decimal("64"),
        )

    def test_receives_total_portions_without_defining_an_age_master(self):
        # The caller aggregates adult 1.0 / child 0.8 / infant 0.0 factors.
        # A future master change must not require a new age-code table here.
        self.assertEqual(
            scale_recipe_ingredient_amount(Decimal("100"), 2, Decimal("1.4")), Decimal("70"),
        )

    def test_known_zero_amount_or_target_is_zero(self):
        for amount, portions in (("0", "4.4"), ("100", "0"), ("0", "0")):
            with self.subTest(amount=amount, portions=portions):
                self.assertEqual(
                    scale_recipe_ingredient_amount(Decimal(amount), 2, Decimal(portions)), Decimal("0"),
                )

    def test_unknown_amount_stays_unknown_even_for_zero_portions(self):
        for portions in ("0", "0.8", "4.4"):
            with self.subTest(portions=portions):
                self.assertIsNone(scale_recipe_ingredient_amount(None, 2, Decimal(portions)))

    def test_small_registered_amount_is_not_quantized_to_two_places(self):
        self.assertEqual(
            scale_recipe_ingredient_amount(Decimal("0.01"), 2, Decimal("0.8")), Decimal("0.004"),
        )

    def test_ingredient_amount_at_database_upper_bound(self):
        # recipe_ingredients.amount is numeric(6,2), not stock content_amount.
        self.assertEqual(
            scale_recipe_ingredient_amount(Decimal("9999.99"), 1, Decimal("10")), Decimal("99999.90"),
        )

    def test_registered_servings_at_positive_smallint_upper_bound(self):
        self.assertEqual(
            scale_recipe_ingredient_amount(Decimal("327.67"), 32767, Decimal("10")), Decimal("0.1"),
        )

    def test_multiplication_precedes_division(self):
        # (1 / 3) * 3 would retain a rounding error at precision 28.
        self.assertEqual(scale_recipe_ingredient_amount(Decimal("1"), 3, Decimal("3")), Decimal("1"))

    def test_repeating_decimal_uses_provisional_28_significant_digits(self):
        for denominator, expected in (
            (3, "0.3333333333333333333333333333"),
            (6, "0.1666666666666666666666666667"),
        ):
            with self.subTest(denominator=denominator):
                self.assertEqual(
                    scale_recipe_ingredient_amount(Decimal("1"), denominator, Decimal("1")), Decimal(expected),
                )

    def test_low_caller_precision_does_not_round_finite_result(self):
        with localcontext() as caller:
            caller.prec = 6
            self.assertEqual(
                scale_recipe_ingredient_amount(Decimal("9999.99"), 1, Decimal("10")), Decimal("99999.90"),
            )
            self.assertEqual(caller.prec, 6)

    def test_high_caller_precision_does_not_change_provisional_precision(self):
        with localcontext() as caller:
            caller.prec = 50
            self.assertEqual(
                scale_recipe_ingredient_amount(Decimal("1"), 3, Decimal("1")),
                Decimal("0.3333333333333333333333333333"),
            )
            self.assertEqual(caller.prec, 50)

    def test_caller_context_and_flags_are_preserved_on_success(self):
        with localcontext() as caller:
            caller.prec = 6
            caller.rounding = ROUND_UP
            caller.traps[Inexact] = True
            caller.clear_flags()
            before = repr(caller)
            result = scale_recipe_ingredient_amount(Decimal("1"), 3, Decimal("1"))
            self.assertEqual(result, Decimal("0.3333333333333333333333333333"))
            self.assertIs(getcontext(), caller)
            self.assertEqual(repr(caller), before)

    def test_caller_context_is_preserved_on_invalid_input(self):
        with localcontext(Context(prec=6)) as caller:
            before = repr(caller)
            with self.assertRaises(ValueError):
                scale_recipe_ingredient_amount(Decimal("1"), 0, Decimal("1"))
            self.assertIs(getcontext(), caller)
            self.assertEqual(repr(caller), before)

    def test_registered_servings_must_be_positive(self):
        for servings in (0, -1):
            with self.subTest(servings=servings), self.assertRaises(ValueError):
                scale_recipe_ingredient_amount(Decimal("1"), servings, Decimal("1"))

    def test_registered_servings_must_be_integer_without_coercion(self):
        for servings in (None, True, False, 2.0, "2", Decimal("2")):
            with self.subTest(servings=servings), self.assertRaises(TypeError):
                scale_recipe_ingredient_amount(Decimal("1"), servings, Decimal("1"))

    def test_amount_and_portions_reject_non_decimal_values(self):
        for index in (0, 2):
            for invalid in (True, False, 1, 0.8, "0.8", [], {}):
                values = [Decimal("1"), 2, Decimal("4.4")]
                values[index] = invalid
                with self.subTest(index=index, invalid=invalid), self.assertRaises(TypeError):
                    scale_recipe_ingredient_amount(*values)

    def test_target_portions_cannot_be_unknown(self):
        with self.assertRaises(TypeError):
            scale_recipe_ingredient_amount(Decimal("1"), 2, None)

    def test_amount_and_portions_reject_negative_and_nonfinite_values(self):
        for index in (0, 2):
            for invalid in ("-0.01", "NaN", "sNaN", "Infinity", "-Infinity"):
                values = [Decimal("1"), 2, Decimal("4.4")]
                values[index] = Decimal(invalid)
                with self.subTest(index=index, invalid=invalid), self.assertRaises(ValueError):
                    scale_recipe_ingredient_amount(*values)

    def test_unknown_amount_does_not_hide_invalid_servings(self):
        for servings, error in ((0, ValueError), (-1, ValueError), (None, TypeError), (True, TypeError)):
            with self.subTest(servings=servings), self.assertRaises(error):
                scale_recipe_ingredient_amount(None, servings, Decimal("1"))

    def test_unknown_amount_does_not_hide_invalid_portions(self):
        for portions, error in (
            (None, TypeError), (1.0, TypeError), (Decimal("-1"), ValueError),
            (Decimal("NaN"), ValueError), (Decimal("Infinity"), ValueError),
        ):
            with self.subTest(portions=portions), self.assertRaises(error):
                scale_recipe_ingredient_amount(None, 2, portions)


class RecipeCookingWaterScalingTests(unittest.TestCase):
    def test_registered_integer_water_is_scaled_for_target_portions_as_decimal(self):
        result = scale_recipe_cooking_water_ml(600, 2, Decimal("4.4"))
        self.assertEqual(result, Decimal("1320"))
        self.assertIsInstance(result, Decimal)

    def test_zero_water_and_zero_target_portions_are_known_zero(self):
        for water, portions in ((0, "4.4"), (600, "0"), (0, "0")):
            with self.subTest(water=water, portions=portions):
                self.assertEqual(scale_recipe_cooking_water_ml(water, 2, Decimal(portions)), Decimal("0"))

    def test_fractional_and_repeating_water_are_not_converted_to_integers(self):
        for water, servings, portions, expected in (
            (1, 2, "0.8", "0.4"),
            (1, 3, "1", "0.3333333333333333333333333333"),
            (1, 3, "3", "1"),
        ):
            with self.subTest(servings=servings, portions=portions):
                self.assertEqual(scale_recipe_cooking_water_ml(water, servings, Decimal(portions)), Decimal(expected))

    def test_water_at_database_integer_upper_bound_is_not_overflowed_or_rounded_to_integer(self):
        self.assertEqual(scale_recipe_cooking_water_ml(2147483647, 1, Decimal("4.4")), Decimal("9448928046.8"))

    def test_water_rejects_null_boolean_and_noninteger_values_without_coercion(self):
        for invalid in (None, True, False, 600.0, "600", Decimal("600"), [], {}):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                scale_recipe_cooking_water_ml(invalid, 2, Decimal("4.4"))
        with self.assertRaises(ValueError):
            scale_recipe_cooking_water_ml(-1, 2, Decimal("4.4"))

    def test_zero_water_does_not_hide_invalid_servings(self):
        for servings, error in ((0, ValueError), (-1, ValueError), (True, TypeError),
                                (None, TypeError), (2.0, TypeError), ("2", TypeError)):
            with self.subTest(servings=servings), self.assertRaises(error):
                scale_recipe_cooking_water_ml(0, servings, Decimal("0"))

    def test_water_target_portions_reject_invalid_types(self):
        for invalid in (None, True, 1, 4.4, "4.4"):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                scale_recipe_cooking_water_ml(0, 2, invalid)

    def test_water_target_portions_reject_negative_and_nonfinite_values(self):
        for invalid in ("-1", "NaN", "sNaN", "Infinity", "-Infinity"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                scale_recipe_cooking_water_ml(0, 2, Decimal(invalid))

    def test_water_conversion_preserves_caller_precision_traps_and_flags(self):
        with localcontext(Context(prec=6, rounding=ROUND_UP)) as caller:
            caller.traps[Inexact] = True
            before = repr(caller)
            self.assertEqual(scale_recipe_cooking_water_ml(1, 6, Decimal("1")),
                             Decimal("0.1666666666666666666666666667"))
            self.assertIs(getcontext(), caller)
            self.assertEqual(repr(caller), before)


class RecipeScalingIntegrationTests(unittest.TestCase):
    def test_family_aggregation_scaling_and_shortage_use_the_same_portion_basis(self):
        with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
            portions = total_portions([Decimal("1"), Decimal("1"), *[Decimal("0.8")] * 3, Decimal("0")])
            required = scale_recipe_ingredient_amount(Decimal("200"), 2, portions)
            self.assertEqual(portions, Decimal("4.4"))
            self.assertEqual(required, Decimal("440"))
            self.assertEqual(calculate_shortage(required, Decimal("300")), Decimal("140"))

    def test_full_pipeline_local_context_protects_shortage_from_lower_outer_precision(self):
        with localcontext(Context(prec=6, rounding=ROUND_UP)) as outer:
            outer.traps[Inexact] = True
            before = repr(outer)
            with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
                portions = total_portions([Decimal("1"), Decimal("1"), *[Decimal("0.8")] * 3])
                required = scale_recipe_ingredient_amount(Decimal("9999.99"), 2, portions)
                shortage = calculate_shortage(required, Decimal("10000"))
            self.assertEqual(required, Decimal("21999.978"))
            self.assertEqual(shortage, Decimal("11999.978"))
            self.assertIs(getcontext(), outer)
            self.assertEqual(repr(outer), before)

    def test_scaling_alone_does_not_protect_subsequent_lower_precision_arithmetic(self):
        # This is the remaining caller precondition, not a new rounding policy.
        with localcontext(Context(prec=6, rounding=ROUND_HALF_EVEN)):
            portions = total_portions([Decimal("1"), Decimal("1"), *[Decimal("0.8")] * 3])
            required = scale_recipe_ingredient_amount(Decimal("9999.99"), 2, portions)
            self.assertEqual(required, Decimal("21999.978"))
            self.assertEqual(calculate_shortage(required, Decimal("10000")), Decimal("12000.0"))

    def test_unknown_and_zero_amounts_remain_distinct_through_shortage_calculation(self):
        with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
            for factors in ([Decimal("1"), Decimal("0.8")], [Decimal("0")]):
                with self.subTest(factors=factors):
                    portions = total_portions(factors)
                    unknown = scale_recipe_ingredient_amount(None, 2, portions)
                    zero = scale_recipe_ingredient_amount(Decimal("0"), 2, portions)
                    self.assertIsNone(calculate_shortage(unknown, Decimal("0")))
                    self.assertEqual(calculate_shortage(zero, Decimal("0")), Decimal("0"))

    def test_cooking_water_is_a_separate_subtotal_not_added_to_three_day_reference(self):
        with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
            portions = total_portions([Decimal("1"), Decimal("1"), *[Decimal("0.8")] * 3, Decimal("0")])
            cooking = sum_amounts(scale_recipe_cooking_water_ml(600, 2, portions) for _ in range(9))
            reference = three_day_water_reference_ml(6)  # infant counts as one real person for the reference
            self.assertEqual(cooking, Decimal("11880"))
            self.assertEqual(reference, Decimal("54000"))
            self.assertEqual(calculate_shortage(reference, Decimal("20000")), Decimal("34000"))

    def test_pipeline_precision_does_not_make_repeating_decimals_exact(self):
        with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
            portions = total_portions([Decimal("1")])
            one_third = scale_recipe_ingredient_amount(Decimal("1"), 3, portions)
            self.assertEqual(sum_amounts([one_third] * 3), Decimal("0.9999999999999999999999999999"))


if __name__ == "__main__":
    unittest.main()
