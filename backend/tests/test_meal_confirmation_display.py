"""Unknown display grouping never changes ingredient demand or stock consumption."""

from dataclasses import replace
from decimal import Decimal
import unittest

from services.meal_confirmation_display import build_ingredient_display
from services.meal_stock_allocation import AllocationIssue, DishRequest, MealRequest, calculate_plan, calculate_today
from tests.test_meal_stock_allocation import recipe, stock


class MealConfirmationDisplayTests(unittest.TestCase):
    def inputs(self, *, name="材料", unit="bag", category="fish", amount="0.4"):
        main = recipe("0.4", "bag")
        other = recipe(amount, unit, category=category).model_copy(update={"id": "2"})
        other.ingredients[0].name = name
        recipes = {main.id: main, other.id: other}
        request = MealRequest((DishRequest(main, (Decimal("1"),)),
                               DishRequest(other, (Decimal("0.8"),))))
        stocks = [stock(amount=None, unit=None, reason="BULK_AMOUNT_UNKNOWN")]
        return request, stocks, recipes

    def display(self, calc, recipes, unknown=frozenset()):
        return build_ingredient_display(calc, recipes, unknown, {"bag": "袋", "meal": "食"})

    def test_shared_unknown_bulk_and_proven_prior_cause_group_to_one_pair(self):
        request, stocks, recipes = self.inputs()
        calc = calculate_today([request], stocks)[0]
        before = repr(calc)
        additional, shortages = self.display(calc, recipes)
        self.assertEqual([r.name for r in additional], ["材料"])
        self.assertEqual(additional[0].quantity_text, "量を確認し、調理後に残量を更新してください")
        self.assertEqual(len(shortages), 1)
        self.assertIsNone(shortages[0].missing_quantity)
        self.assertEqual(shortages[0].calculation_status, "unknown")
        self.assertEqual([d.ingredients[0].required_amount for d in calc.dishes],
                         [Decimal("0.2"), Decimal("0.16")])
        self.assertEqual(repr(calc), before)
        first = calc.dishes[0].ingredients[0].issues
        prior = next(i for i in calc.dishes[1].ingredients[0].issues if i.code == "PRIOR_ALLOCATION_UNKNOWN")
        self.assertEqual(prior.causes, first)

    def test_different_name_category_or_unit_retains_both(self):
        for change in ({"name": "別材料"}, {"category": "another"}, {"unit": "meal"}):
            with self.subTest(change=change):
                request, stocks, recipes = self.inputs(**change)
                if "category" in change:
                    stocks.append(stock("102", None, None, category="another", reason="BULK_AMOUNT_UNKNOWN"))
                calc = calculate_today([request], stocks)[0]
                additional, shortages = self.display(calc, recipes)
                self.assertEqual(len(additional), 2)
                self.assertEqual(len(shortages), 2)

    def test_each_today_candidate_and_each_plan_meal_keeps_its_own_confirmation(self):
        request, stocks, recipes = self.inputs()
        for calculations in (calculate_today([request] * 3, stocks), calculate_plan([request] * 9, stocks).meals):
            with self.subTest(meals=len(calculations)):
                for calc in calculations:
                    additional, shortages = self.display(calc, recipes)
                    self.assertEqual((len(additional), len(shortages)), (1, 1))

    def test_different_reason_stock_or_unproven_prior_is_not_grouped(self):
        request, stocks, recipes = self.inputs()
        calc = calculate_today([request], stocks)[0]
        for issues in (
            (AllocationIssue("STOCK_UNIT_UNKNOWN", "101"),),
            (AllocationIssue("STOCK_AMOUNT_UNKNOWN", "102", "BULK_AMOUNT_UNKNOWN"),),
            (AllocationIssue("STOCK_AMOUNT_UNKNOWN", "101", "CONTENT_UNKNOWN"),),
            (AllocationIssue("PRIOR_ALLOCATION_UNKNOWN"),),
            (AllocationIssue("PRIOR_ALLOCATION_UNKNOWN"), *calc.dishes[0].ingredients[0].issues),
            (AllocationIssue("ALLOCATION_PRECISION_UNKNOWN"),),
        ):
            with self.subTest(issues=issues):
                other = replace(calc.dishes[1].ingredients[0], issues=issues)
                changed = replace(calc, dishes=(calc.dishes[0], replace(calc.dishes[1], ingredients=(other,))))
                additional, shortages = self.display(changed, recipes)
                self.assertEqual((len(additional), len(shortages)), (2, 2))

    def test_missing_material_amount_or_unit_is_not_assumed_same_root(self):
        for change in ({"amount": None}, {"unit": None}):
            request, stocks, recipes = self.inputs(**change)
            calc = calculate_today([request], stocks)[0]
            self.assertEqual(len(self.display(calc, recipes)[0]), 2)

    def test_missing_category_is_not_assumed_identical(self):
        request, stocks, recipes = self.inputs()
        calc = calculate_today([request], stocks)[0]
        # Missing grouping metadata must not trigger a guess or recalculate demand.
        for r in recipes.values():
            r.ingredients[0].category_minor_code = None
        self.assertEqual(len(self.display(calc, recipes)[0]), 2)

    def test_known_shortages_keep_both_amounts_and_matching_display_order(self):
        request, _, recipes = self.inputs()
        calc = calculate_today([request], [stock(amount="0", unit="bag")])[0]
        additional, shortages = self.display(calc, recipes)
        self.assertEqual([r.missing_quantity for r in shortages], [Decimal("0.2"), Decimal("0.16")])
        self.assertEqual([r.quantity_text for r in additional], ["1袋", "1袋"])
        self.assertEqual([r.name for r in additional], [r.name for r in shortages])

    def test_known_package_stock_has_no_warning_after_ceiling(self):
        request, _, recipes = self.inputs()
        calc = calculate_today([request], [stock(amount="80", unit="bag")],
                               whole_package_units=frozenset({"bag"}))[0]
        self.assertEqual(self.display(calc, recipes), ([], []))
        self.assertEqual(calc.stock_usage_totals[0].amount, Decimal("1"))

    def test_unknown_saved_consumption_without_proven_cause_is_kept_separately(self):
        request, _, recipes = self.inputs()
        calc = calculate_today([request], [stock(amount="80", unit="bag")])[0]
        additional, shortages = self.display(calc, recipes, frozenset({"101"}))
        self.assertEqual((len(additional), len(shortages)), (2, 2))
        self.assertTrue(all(r.missing_quantity is None for r in shortages))

    def test_known_shortage_after_grouped_unknown_stays_paired(self):
        request, stocks, recipes = self.inputs()
        last = recipe("2", "meal", category="another").model_copy(update={"id": "3"})
        recipes[last.id] = last
        request = MealRequest((*request.dishes, DishRequest(last, (Decimal("1"),))))
        calc = calculate_today([request], stocks)[0]
        additional, shortages = self.display(calc, recipes)
        self.assertEqual([r.calculation_status for r in shortages], ["unknown", "verified"])
        self.assertEqual([r.quantity_text for r in additional][1], "1食")
        self.assertEqual(shortages[1].missing_quantity, Decimal("1"))
        self.assertEqual([r.name for r in additional], [r.name for r in shortages])

    def test_identical_expiry_or_unit_mismatch_causes_group_within_one_meal(self):
        request, _, recipes = self.inputs()
        for test_stock in (stock(unit="meal"), stock(unit="bag", day=None)):
            calc = calculate_today([request], [test_stock])[0]
            additional, shortages = self.display(calc, recipes)
            self.assertEqual((len(additional), len(shortages)), (1, 1))

    def test_assumed_household_seasoning_does_not_create_a_shortage(self):
        request, stocks, recipes = self.inputs()
        for r in recipes.values():
            r.ingredients[0].from_stock = False
        calc = calculate_today([request], stocks)[0]
        self.assertEqual(self.display(calc, recipes), ([], []))
