"""Package consumption is separate from the unchanged Decimal material need."""

from datetime import date
from decimal import Decimal
import unittest

from pydantic import ValidationError

from schemas.meal_proposals import MealItemToSave, StockUseToSave
from services.meal_stock_allocation import DishRequest, MealRequest, calculate_plan, calculate_today
from services.meal_proposal_integration import _PACKAGES as PACKAGES
from tests.test_meal_stock_allocation import meal, recipe, stock



class MealPackageAllocationTests(unittest.TestCase):
    def test_required_material_stays_fractional_but_consumption_is_ceil(self):
        for unit in PACKAGES:
            with self.subTest(unit=unit):
                result = calculate_plan([meal(recipe('0.5', unit, servings=1), ('1', '1', '0.8', '0.8', '0.8'))],
                                        [stock(amount='3', unit=unit)], whole_package_units=PACKAGES)
                item = result.meals[0].dishes[0].ingredients[0]
                self.assertEqual(item.required_amount, Decimal('2.20'))
                self.assertEqual(item.allocated_amount, Decimal('2.20'))
                self.assertEqual(item.shortage_amount, Decimal('0'))
                self.assertEqual(result.meals[0].stock_usage_totals[0].amount, Decimal('3'))
                self.assertEqual(result.stock_usage_totals[0].amount, Decimal('3'))

    def test_piece_80_for_1_8_portions_preserves_need_and_uses_two_per_meal(self):
        request = meal(recipe('1', 'piece', servings=1), ('1', '0.8'))
        stocks = [stock(amount='80', unit='piece')]
        candidates = calculate_today([request] * 3, stocks, whole_package_units=PACKAGES)
        for candidate in candidates:
            self.assertEqual(candidate.dishes[0].ingredients[0].required_amount, Decimal('1.8'))
            self.assertEqual(candidate.stock_usage_totals[0].amount, Decimal('2'))
        plan = calculate_plan([request] * 9, stocks, whole_package_units=PACKAGES)
        self.assertEqual([m.stock_usage_totals[0].amount for m in plan.meals], [Decimal('2')] * 9)
        self.assertEqual(plan.stock_usage_totals[0].amount, Decimal('18'))
        self.assertTrue(all(m.dishes[0].ingredients[0].required_amount == Decimal('1.8') for m in plan.meals))

    def test_piece_integer_fraction_and_shortage_keep_known_material_amounts(self):
        for need, available, consumed, shortage in (
            ('2', '80', '2', '0'), ('1.8', '80', '2', '0'), ('1.8', '1', '1', '0.8'), ('1.8', '0', '0', '1.8'),
        ):
            with self.subTest(need=need, available=available):
                result = calculate_plan([meal(recipe(need, 'piece', servings=1))],
                                        [stock(amount=available, unit='piece')], whole_package_units=PACKAGES)
                material = result.meals[0].dishes[0].ingredients[0]
                self.assertEqual(material.required_amount, Decimal(need))
                self.assertEqual(material.shortage_amount, Decimal(shortage))
                self.assertEqual(sum((u.amount for u in result.stock_usage_totals), Decimal('0')), Decimal(consumed))
                self.assertTrue(result.allocation_resolved)

    def test_piece_unknown_and_mismatched_units_are_not_converted_or_filled(self):
        request = meal(recipe('1', 'piece', servings=1), ('1', '0.8'))
        for inventory, issue in (
            (stock(amount=None, unit='piece', reason='BULK_AMOUNT_UNKNOWN'), 'STOCK_AMOUNT_UNKNOWN'),
            (stock(amount='80', unit='pack'), 'UNIT_MISMATCH'),
        ):
            with self.subTest(issue=issue):
                result = calculate_plan([request], [inventory], whole_package_units=PACKAGES)
                material = result.meals[0].dishes[0].ingredients[0]
                self.assertEqual(material.required_amount, Decimal('1.8'))
                self.assertIsNone(material.allocated_amount)
                self.assertIn(issue, [i.code for i in material.issues])
                self.assertEqual(result.stock_usage_totals, ())

    def test_opened_remainder_is_not_available_for_the_next_meal(self):
        result = calculate_plan([meal(recipe('0.5', servings=1))] * 2, [stock(amount='1')],
                                whole_package_units=PACKAGES)
        self.assertEqual(result.meals[0].dishes[0].ingredients[0].shortage_amount, Decimal('0'))
        self.assertEqual(result.meals[1].dishes[0].ingredients[0].shortage_amount, Decimal('0.5'))
        self.assertEqual(result.stock_usage_totals[0].amount, Decimal('1'))

    def test_piece_opened_remainder_cannot_fund_later_meal(self):
        request = meal(recipe('1', 'piece', servings=1), ('1', '0.8'))
        result = calculate_plan([request] * 2, [stock(amount='2', unit='piece')], whole_package_units=PACKAGES)
        self.assertEqual(result.meals[0].stock_usage_totals[0].amount, Decimal('2'))
        self.assertEqual(result.meals[1].stock_usage_totals, ())
        self.assertEqual(result.meals[1].dishes[0].ingredients[0].shortage_amount, Decimal('1.8'))

    def test_main_and_alternative_share_opened_package_within_one_meal(self):
        for unit in PACKAGES:
            with self.subTest(unit=unit):
                request = MealRequest((DishRequest(recipe('0.5', unit, servings=1), (Decimal('1'),)),
                                       DishRequest(recipe('0.5', unit, servings=1), (Decimal('0.8'),))))
                result = calculate_plan([request], [stock(amount='1', unit=unit)], whole_package_units=PACKAGES)
                self.assertEqual([d.ingredients[0].shortage_amount for d in result.meals[0].dishes], [Decimal('0')] * 2)
                self.assertEqual(result.stock_usage_totals[0].amount, Decimal('1'))

    def test_earliest_lots_and_today_independent_candidates(self):
        request = meal(recipe('1.2', servings=1))
        result = calculate_plan([request], [stock('102', amount='1', day=3), stock('101', amount='1', day=1)],
                                whole_package_units=PACKAGES)
        self.assertEqual([(u.stock_id, u.amount) for u in result.meals[0].stock_usage_totals],
                         [('101', Decimal('1')), ('102', Decimal('1'))])
        candidates = calculate_today([meal(recipe('0.5', servings=1))] * 2, [stock(amount='1')],
                                     whole_package_units=PACKAGES)
        self.assertEqual([r.stock_usage_totals[0].amount for r in candidates], [Decimal('1')] * 2)

    def test_unagreed_units_and_unknown_material_are_not_rounded_or_filled(self):
        result = calculate_plan([meal(recipe('0.5', 'box', servings=1))], [stock(unit='box')],
                                whole_package_units=PACKAGES)
        self.assertEqual(result.stock_usage_totals[0].amount, Decimal('0.5'))
        result = calculate_plan([meal(recipe(None))], [stock()], whole_package_units=PACKAGES)
        self.assertIsNone(result.meals[0].dishes[0].ingredients[0].required_amount)
        self.assertFalse(result.allocation_resolved)
        self.assertEqual(result.stock_usage_totals, ())

    def test_bag_meal_integer_fraction_zero_shortage_and_quantity_boundaries(self):
        for unit in ('bag', 'meal'):
            for need, available, consumed, shortage in (
                ('0.01', '80', '1', '0'), ('1', '80', '1', '0'), ('1.8', '80', '2', '0'),
                ('2.00', '80', '2', '0'), ('2.01', '80', '3', '0'), ('999', '999', '999', '0'),
                ('1.8', '1', '1', '0.8'), ('1.8', '0', '0', '1.8'),
            ):
                with self.subTest(unit=unit, need=need, available=available):
                    result = calculate_plan([meal(recipe(need, unit, servings=1))],
                        [stock(amount=available, unit=unit)], whole_package_units=PACKAGES)
                    material = result.meals[0].dishes[0].ingredients[0]
                    self.assertEqual(material.required_amount, Decimal(need))
                    self.assertEqual(material.shortage_amount, Decimal(shortage))
                    self.assertEqual(sum((u.amount for u in result.stock_usage_totals), Decimal(0)), Decimal(consumed))
            zero = calculate_plan([meal(recipe('1', unit, servings=1), ('0',))],
                [stock(amount='80', unit=unit)], whole_package_units=PACKAGES)
            self.assertEqual(zero.stock_usage_totals, ())
            self.assertEqual(zero.meals[0].dishes[0].ingredients[0].required_amount, Decimal(0))

    def test_bag_meal_sum_main_and_alternative_before_ceiling_each_stock_lot(self):
        for unit in ('bag', 'meal'):
            with self.subTest(unit=unit):
                request = MealRequest((DishRequest(recipe('0.2', unit, servings=1), (Decimal('1'),)),
                                       DishRequest(recipe('0.2', unit, servings=1), (Decimal('0.8'),))))
                result = calculate_plan([request], [stock(amount='9', unit=unit)], whole_package_units=PACKAGES)
                self.assertEqual([d.ingredients[0].required_amount for d in result.meals[0].dishes],
                                 [Decimal('0.2'), Decimal('0.16')])
                self.assertEqual(result.stock_usage_totals[0].amount, Decimal('1'))
                split = calculate_plan([meal(recipe('1.8', unit, servings=1))],
                    [stock('101', '1', unit, day=1), stock('102', '2', unit, day=2)], whole_package_units=PACKAGES)
                self.assertEqual([(u.stock_id, u.amount) for u in split.stock_usage_totals],
                                 [('101', Decimal('1')), ('102', Decimal('1'))])

    def test_bag_meal_today_independent_nine_meals_cumulative_and_no_remainder_carry(self):
        for unit in ('bag', 'meal'):
            request = meal(recipe('1', unit, servings=1), ('1', '0.8'))
            inventory = [stock(amount='80', unit=unit)]
            self.assertEqual([m.stock_usage_totals[0].amount for m in calculate_today(
                [request] * 3, inventory, whole_package_units=PACKAGES)], [Decimal('2')] * 3)
            plan = calculate_plan([request] * 9, inventory, whole_package_units=PACKAGES)
            self.assertEqual([m.stock_usage_totals[0].amount for m in plan.meals], [Decimal('2')] * 9)
            self.assertEqual(plan.stock_usage_totals[0].amount, Decimal('18'))
            short = calculate_plan([meal(recipe('0.5', unit, servings=1))] * 2,
                [stock(amount='1', unit=unit)], whole_package_units=PACKAGES)
            self.assertEqual(short.meals[1].stock_usage_totals, ())
            self.assertEqual(short.meals[1].dishes[0].ingredients[0].shortage_amount, Decimal('0.5'))

    def test_bag_meal_unknown_quantity_amount_and_unit_mismatch_remain_unknown(self):
        for unit in ('bag', 'meal'):
            request = meal(recipe('1', unit, servings=1), ('1', '0.8'))
            for inventory, expected in ((stock(amount=None, unit=unit, reason='BULK_AMOUNT_UNKNOWN'), 'STOCK_AMOUNT_UNKNOWN'),
                                        (stock(amount='80', unit='box'), 'UNIT_MISMATCH')):
                with self.subTest(unit=unit, expected=expected):
                    result = calculate_plan([request], [inventory], whole_package_units=PACKAGES)
                    material = result.meals[0].dishes[0].ingredients[0]
                    self.assertIsNone(material.allocated_amount)
                    self.assertIsNone(material.shortage_amount)
                    self.assertIn(expected, [issue.code for issue in material.issues])
                    self.assertEqual(result.stock_usage_totals, ())
            unknown = calculate_plan([meal(recipe(None, unit))], [stock(unit=unit)], whole_package_units=PACKAGES)
            self.assertIsNone(unknown.meals[0].dishes[0].ingredients[0].required_amount)
            with self.assertRaises(ValueError):
                calculate_plan([request], [stock(amount='1.5', unit=unit)], whole_package_units=PACKAGES)

    def test_non_integer_package_inventory_is_rejected(self):
        with self.assertRaises(ValueError):
            calculate_plan([meal()], [stock(amount='1.5')], whole_package_units=PACKAGES)


class PhysicalStockUseContractTests(unittest.TestCase):
    @staticmethod
    def use(**changes):
        return StockUseToSave(**(dict(stock_id='1', stock_version=1, stock_name='提案時の名前',
                                      quantity=1, calculation_status='verified', expires_on=date(2090, 1, 1),
                                      expiry_precision='day', unit_id='1') | changes))

    def test_physical_quantity_rejects_fraction_and_coercion_instead_of_rounding(self):
        self.assertEqual(self.use().quantity, 1)
        self.assertEqual(self.use(quantity=2147483647).quantity, 2147483647)
        for amount in (Decimal('0.5'), Decimal('1'), 1.0, True, '1', 0, -1, 2147483648):
            with self.subTest(quantity=amount), self.assertRaises(ValidationError):
                self.use(quantity=amount)

    def test_unknown_is_null_with_status_never_zero_or_verified_null(self):
        self.assertIsNone(self.use(quantity=None, calculation_status='unknown').quantity)
        for values in ({'quantity': None}, {'quantity': 1, 'calculation_status': 'unknown'}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.use(**values)

    def test_duplicate_physical_stock_uses_cannot_double_count_within_one_meal(self):
        use = self.use()
        with self.assertRaises(ValidationError):
            MealItemToSave(recipe_id='1', rank=1, servings=Decimal('1'), stock_uses=(use, use))
