"""DB-free calculation and request-local, provisional material allocations."""

from datetime import date, datetime
from decimal import Context, Decimal, Inexact, ROUND_UP, getcontext, localcontext
import unittest

from schemas.recipe_search import RecipeSearchIngredient, RecipeSearchRecipe
from services.meal_stock_allocation import (
    AvailableStock,
    DishRequest,
    MealRequest,
    calculate_plan,
    calculate_today,
)


def recipe(amount="2", unit="can", *, category="fish", servings=2, water=100, extra=()):
    ingredient = RecipeSearchIngredient(
        id="11", name="材料", from_stock=True, category_major_code=None,
        category_minor_code=category, amount=None if amount is None else Decimal(amount), unit_code=unit,
    )
    return RecipeSearchRecipe(
        id="1", code="example", name="登録料理", servings=servings, cook_minutes=5, steps=["手順"],
        can_be_main_meal=True, cooking_method="非加熱", uses_fire=False, uses_microwave=False,
        uses_cooking_water=water > 0, cooking_water_ml=water,
        has_staple=False, has_protein=True, has_vegetable=False, note=None,
        ingredients=[ingredient, *extra], tags=[],
    )


def meal(r=None, factors=("1",)):
    return MealRequest((DishRequest(r or recipe(), tuple(Decimal(v) for v in factors)),))


def stock(sid="101", amount="3", unit="can", *, category="fish", day=2, reason=None):
    return AvailableStock(
        stock_id=sid, category_minor_code=category, unit_code=unit,
        available_amount=None if amount is None else Decimal(amount),
        expires_on=None if day is None else date(2030, 1, day), unknown_reason=reason,
    )


class MealStockAllocationTests(unittest.TestCase):
    def test_scales_material_water_and_shortage_for_4_4_portions(self):
        plan = calculate_plan([meal(recipe("1", "meal", servings=1, water=250),
                                    ("1", "1", "0.8", "0.8", "0.8", "0"))], [stock(unit="meal")])
        dish = plan.meals[0].dishes[0]
        self.assertEqual(dish.target_portions, Decimal("4.4"))
        self.assertEqual(dish.cooking_water_ml, Decimal("1100"))
        material = dish.ingredients[0]
        self.assertEqual(material.required_amount, Decimal("4.4"))
        self.assertEqual(material.allocated_amount, Decimal("3"))
        self.assertEqual(material.shortage_amount, Decimal("1.4"))
        self.assertTrue(plan.allocation_resolved)  # Known shortage is not unknown.

    def test_allocates_earliest_expiry_then_numeric_stock_id(self):
        stocks = [stock("10", "2", day=3), stock("9", "1", day=1), stock("2", "1", day=1)]
        plan = calculate_plan([meal(recipe("3", servings=1))], stocks)
        uses = plan.meals[0].dishes[0].ingredients[0].stock_uses
        self.assertEqual([(u.stock_id, u.amount) for u in uses],
                         [("2", Decimal("1")), ("9", Decimal("1")), ("10", Decimal("1"))])

    def test_today_candidates_each_start_with_the_original_stock(self):
        results = calculate_today([meal(), meal()], [stock(amount="1")])
        self.assertEqual(len(results), 2)
        for result in results:
            self.assertEqual(result.dishes[0].ingredients[0].shortage_amount, Decimal("0"))

    def test_plan_deducts_prior_material_allocations(self):
        plan = calculate_plan([meal(), meal()], [stock(amount="1")])
        self.assertEqual([m.dishes[0].ingredients[0].shortage_amount for m in plan.meals],
                         [Decimal("0"), Decimal("1")])
        self.assertEqual(plan.stock_usage_totals[0].amount, Decimal("1"))

    def test_nine_meals_share_one_ledger_and_total_scaled_water(self):
        plan = calculate_plan([meal()] * 9, [stock(amount="8")])
        self.assertEqual(plan.meals[-1].dishes[0].ingredients[0].shortage_amount, Decimal("1"))
        self.assertEqual(plan.stock_usage_totals[0].amount, Decimal("8"))
        self.assertEqual(plan.cooking_water_ml, Decimal("450"))

    def test_main_and_alternative_share_stock_and_only_their_assigned_portions(self):
        request = MealRequest((DishRequest(recipe(), (Decimal("1"),)),
                               DishRequest(recipe(), (Decimal("0.8"),))))
        result = calculate_plan([request], [stock(amount="1.5")])
        self.assertEqual(result.cooking_water_ml, Decimal("90"))
        self.assertEqual(result.meals[0].dishes[1].ingredients[0].shortage_amount, Decimal("0.3"))

    def test_matches_minor_category_only_and_never_major_category(self):
        plan = calculate_plan([meal()], [stock(category="different"), stock("102", category=None)])
        self.assertEqual(plan.meals[0].dishes[0].ingredients[0].shortage_amount, Decimal("1"))
        self.assertEqual(plan.stock_usage_totals, ())

    def test_empty_inventory_means_known_shortage(self):
        material = calculate_plan([meal()], []).meals[0].dishes[0].ingredients[0]
        self.assertEqual(material.allocated_amount, Decimal("0"))
        self.assertEqual(material.shortage_amount, Decimal("1"))

    def test_fractional_material_amount_is_not_rounded_to_packages(self):
        material = calculate_plan([meal(recipe("1", servings=1), ("0.8",))],
                                  [stock(amount="1")]).meals[0].dishes[0].ingredients[0]
        self.assertEqual(material.stock_uses[0].amount, Decimal("0.8"))
        self.assertEqual(material.shortage_amount, Decimal("0"))

    def test_unit_mismatch_does_not_infer_content_or_package_conversion(self):
        result = calculate_plan([meal(recipe("70", "g"))], [stock(unit="can")])
        item = result.meals[0].dishes[0].ingredients[0]
        self.assertIsNone(item.allocated_amount)
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.issues[0].code, "UNIT_MISMATCH")
        self.assertFalse(result.allocation_resolved)

    def test_unknown_stock_blocks_optimistic_allocation_even_with_a_known_lot(self):
        result = calculate_plan([meal()], [stock("102", amount="10"),
                                          stock(amount=None, reason="bulk conversion undecided")])
        item = result.meals[0].dishes[0].ingredients[0]
        self.assertIsNone(item.allocated_amount)
        self.assertEqual(item.stock_uses, ())
        self.assertEqual(item.issues[0].reason, "bulk conversion undecided")

    def test_unknown_requirement_blocks_later_use_of_the_same_category(self):
        result = calculate_plan([meal(recipe(None)), meal()], [stock()])
        first, second = [m.dishes[0].ingredients[0] for m in result.meals]
        self.assertIsNone(first.required_amount)
        self.assertIsNone(second.shortage_amount)
        self.assertEqual(second.issues[0].code, "PRIOR_ALLOCATION_UNKNOWN")
        self.assertEqual(result.stock_usage_totals, ())

    def test_unknown_category_does_not_block_independent_categories_or_today_candidates(self):
        meals = [meal(recipe(None)), meal(recipe(category="rice"))]
        result = calculate_plan(meals, [stock(category="rice")])
        self.assertEqual(result.meals[1].dishes[0].ingredients[0].shortage_amount, Decimal("0"))
        today = calculate_today([meal(recipe(None)), meal()], [stock()])
        self.assertEqual(today[1].dishes[0].ingredients[0].shortage_amount, Decimal("0"))

    def test_missing_material_unit_is_not_inferred_from_stock(self):
        item = calculate_plan([meal(recipe(unit=None))], [stock()]).meals[0].dishes[0].ingredients[0]
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.issues[0].code, "MATERIAL_UNIT_UNKNOWN")

    def test_missing_expiry_does_not_choose_an_unagreed_priority(self):
        item = calculate_plan([meal()], [stock(day=None)]).meals[0].dishes[0].ingredients[0]
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.issues[0].code, "EXPIRY_ORDER_UNKNOWN")

    def test_known_zero_stock_needs_no_unit_or_expiry_conversion(self):
        item = calculate_plan([meal()], [stock(amount="0", unit=None, day=None)]).meals[0].dishes[0].ingredients[0]
        self.assertEqual(item.shortage_amount, Decimal("1"))

    def test_seasonings_preserve_unknown_amounts_but_are_not_allocated(self):
        seasoning = RecipeSearchIngredient(id="12", name="塩", from_stock=False,
                                          category_major_code=None, category_minor_code=None,
                                          amount=None, unit_code=None)
        result = calculate_plan([meal(recipe(extra=(seasoning,)))], [stock()])
        item = result.meals[0].dishes[0].ingredients[1]
        self.assertEqual(item.name, "塩")
        self.assertIsNone(item.required_amount)
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.stock_uses, ())
        self.assertTrue(result.allocation_resolved)

    def test_zero_target_preserves_unknown_material_and_zero_water(self):
        result = calculate_plan([meal(recipe(None), ("0",))], [stock()])
        self.assertIsNone(result.meals[0].dishes[0].ingredients[0].required_amount)
        self.assertEqual(result.cooking_water_ml, Decimal("0"))

    def test_zero_target_with_known_material_does_not_consume_unknown_stock(self):
        result = calculate_plan([meal(factors=("0",))], [stock(amount=None, reason="unknown")])
        self.assertEqual(result.meals[0].dishes[0].ingredients[0].shortage_amount, Decimal("0"))
        self.assertTrue(result.allocation_resolved)

    def test_fractional_ml_is_preserved_and_is_not_added_to_a_reference(self):
        result = calculate_plan([meal(recipe(servings=3, water=1))], [stock()])
        self.assertEqual(result.cooking_water_ml, Decimal("0.3333333333333333333333333333"))

    def test_does_not_mutate_input_models_or_stock_between_calls(self):
        request, available = meal(), stock()
        original = request.dishes[0].recipe.model_dump()
        a = calculate_plan([request], [available])
        self.assertEqual(a, calculate_plan([request], [available]))
        self.assertEqual(request.dishes[0].recipe.model_dump(), original)
        self.assertEqual(available.available_amount, Decimal("3"))

    def test_preserves_low_precision_callers_context_and_traps(self):
        with localcontext(Context(prec=6, rounding=ROUND_UP)) as caller:
            caller.traps[Inexact] = True
            before = repr(caller)
            result = calculate_plan([meal(recipe("9999.99", servings=1), ("10",))],
                                    [stock(amount="99999.9")])
            self.assertEqual(result.stock_usage_totals[0].amount, Decimal("99999.9"))
            self.assertIs(getcontext(), caller)
            self.assertEqual(repr(caller), before)

    def test_duplicate_stock_ids_are_rejected_instead_of_double_counted(self):
        with self.assertRaises(ValueError):
            calculate_plan([meal()], [stock(), stock()])

    def test_invalid_stock_amounts_and_missing_unknown_reason_are_rejected(self):
        for amount in ("-1", "NaN", "Infinity"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                stock(amount=amount)
        with self.assertRaises(ValueError):
            stock(amount=None)

    def test_invalid_stock_types_are_not_coerced(self):
        for amount in (True, 1, 0.5, "1"):
            with self.subTest(amount=amount), self.assertRaises(TypeError):
                AvailableStock("101", "fish", "can", amount, date(2030, 1, 1))
        with self.assertRaises(TypeError):
            AvailableStock("101", "fish", "can", Decimal("1"), datetime(2030, 1, 1))

    def test_invalid_portions_and_recipe_types_are_rejected(self):
        for value in (True, 1, "1", Decimal("-1"), Decimal("NaN")):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                calculate_plan([MealRequest((DishRequest(recipe(), (value,)),))], [stock()])
        with self.assertRaises(TypeError):
            DishRequest({}, (Decimal("1"),))

    def test_excess_precision_does_not_silently_erase_remaining_stock(self):
        with localcontext(Context(prec=4)) as caller:
            before = repr(caller)
            result = calculate_plan([meal(recipe("0.01", servings=1), ("0.0000000000000000000000000001",))],
                                    [stock(amount="9999999999999999999999999999")])
            self.assertFalse(result.allocation_resolved)
            self.assertEqual(result.stock_usage_totals, ())
            self.assertEqual(result.meals[0].dishes[0].ingredients[0].issues[0].code,
                             "ALLOCATION_PRECISION_UNKNOWN")
            self.assertEqual(repr(caller), before)

    def test_inexact_allocation_does_not_leave_an_earlier_lot_reserved(self):
        result = calculate_plan([meal(recipe(servings=3))],
                                [stock(amount="0.1", day=1), stock("102", amount="3", day=2)])
        item = result.meals[0].dishes[0].ingredients[0]
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.issues[0].code, "ALLOCATION_PRECISION_UNKNOWN")
        self.assertEqual(result.stock_usage_totals, ())

    def test_empty_candidate_and_plan_inputs_do_not_invent_meals(self):
        self.assertEqual(calculate_today([], []), ())
        result = calculate_plan([], [])
        self.assertEqual(result.meals, ())
        self.assertEqual(result.cooking_water_ml, Decimal("0"))
        self.assertEqual(result.stock_usage_totals, ())

    def test_repeated_materials_in_a_recipe_share_the_same_stock(self):
        second = RecipeSearchIngredient(id="12", name="別の材料行", from_stock=True,
                                        category_major_code=None, category_minor_code="fish",
                                        amount=Decimal("2"), unit_code="can")
        result = calculate_plan([meal(recipe(extra=(second,)))], [stock(amount="1.5")])
        self.assertEqual(result.meals[0].dishes[0].ingredients[1].shortage_amount, Decimal("0.5"))
        self.assertEqual(result.stock_usage_totals[0].amount, Decimal("1.5"))

    def test_verified_stock_amount_at_existing_content_upper_bound(self):
        result = calculate_plan([meal(recipe("9999.99", "ml", servings=1), ("10",))],
                                [stock(amount="998999990.01", unit="ml")])
        item = result.meals[0].dishes[0].ingredients[0]
        self.assertEqual(item.allocated_amount, Decimal("99999.90"))
        self.assertEqual(item.shortage_amount, Decimal("0"))

    def test_zero_cooking_water_stays_zero_for_positive_portions(self):
        result = calculate_plan([meal(recipe(water=0)), meal(recipe(water=0))], [stock()])
        self.assertEqual(result.cooking_water_ml, Decimal("0"))

    def test_missing_stock_unit_is_reported_separately(self):
        item = calculate_plan([meal()], [stock(unit=None)]).meals[0].dishes[0].ingredients[0]
        self.assertEqual(item.issues[0].code, "STOCK_UNIT_UNKNOWN")
        self.assertIsNone(item.shortage_amount)

    def test_stock_ids_are_not_coerced_or_normalized(self):
        for sid in ("0", "01", "-1", "101\n", " 101", "１", "9223372036854775808"):
            with self.subTest(sid=sid), self.assertRaises(ValueError):
                stock(sid)
        with self.assertRaises(TypeError):
            stock(101)
        self.assertEqual(stock("9223372036854775807").stock_id, "9223372036854775807")

    def test_bad_containers_metadata_and_recipe_rows_are_rejected(self):
        for values in (None, True, "bad", {"request": meal()}, [None]):
            with self.subTest(values=values), self.assertRaises(TypeError):
                calculate_plan(values, [])
        for values in (None, "bad", {"stock": stock()}, [None]):
            with self.subTest(values=values), self.assertRaises(TypeError):
                calculate_plan([], values)
        with self.assertRaises(ValueError):
            stock(category=" ")
        with self.assertRaises(ValueError):
            stock(reason="unknown")
        r = recipe()
        r.ingredients.append(r.ingredients[0])
        with self.assertRaises(ValueError):
            calculate_plan([meal(r)], [stock()])

    def test_iterables_are_snapshotted_for_each_today_candidate(self):
        results = calculate_today((meal() for _ in range(2)), (stock(amount="1") for _ in range(1)))
        self.assertEqual([r.dishes[0].ingredients[0].shortage_amount for r in results],
                         [Decimal("0"), Decimal("0")])


if __name__ == "__main__":
    unittest.main()
