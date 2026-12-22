"""Issue #84 arithmetic with DB-master snapshots supplied by a mocked Session."""

from decimal import Decimal, Inexact, ROUND_DOWN, localcontext
from types import SimpleNamespace
import unittest
from unittest import mock

from sqlalchemy.exc import OperationalError

from services.meal_calculations import calculate_stock_content
from services.shopping_list_calculations import ShoppingListCalculationService, StockAmount


def group(code="food", unit="meal", daily="3", uses_age=True):
    return SimpleNamespace(code=code, name=code, amount_unit=unit,
                           daily_amount=Decimal(daily), uses_age_portion=uses_age)


class ShoppingListCalculationTests(unittest.TestCase):
    def setUp(self):
        self.db = mock.MagicMock()
        self.service = ShoppingListCalculationService(self.db)

    def calculate(self, stocks=(), ages=("adult", "adult", "child", "infant"), days=3,
                  groups=None, portions=None, mappings=None):
        self.db.execute.side_effect = [
            [group(), group("water", "ml", "3000", False)] if groups is None else groups,
            [("adult", Decimal("1")), ("child", Decimal("0.8")), ("infant", Decimal("0"))]
            if portions is None else portions,
            [("rice", "food"), ("water_item", "water"), ("excluded", None)]
            if mappings is None else mappings,
        ]
        return self.service.calculate(member_age_codes=ages, days=days, stocks=stocks)

    def test_family_food_and_infant_water_use_master_factors(self):
        result = self.calculate([StockAmount("rice", Decimal("24.99"), "meal"),
                                 StockAmount("water_item", Decimal("12000.99"), "ml")])
        self.assertEqual((result.member_count, result.total_portion), (4, Decimal("2.8")))
        self.assertEqual((result.items[0].required_amount, result.items[0].stock_amount,
                          result.items[0].shortage_amount), (26, 24, 2))
        self.assertEqual((result.items[1].required_amount, result.items[1].stock_amount,
                          result.items[1].shortage_amount), (36000, 12000, 24000))

    def test_round_only_after_summing_and_clamp_shortage(self):
        item = self.calculate([StockAmount("rice", Decimal("12.6"), "meal"),
                               StockAmount("rice", Decimal("13.6"), "meal")]).items[0]
        self.assertEqual((item.required_amount, item.stock_amount, item.shortage_amount), (26, 26, 0))
        self.assertIsNone(item.stock_unknown_reasons)

    def test_integer_required_amount_and_surplus_do_not_add_shortage(self):
        for available, expected in (("17.99", (17, 1)), ("18", (18, 0)), ("100", (100, 0))):
            with self.subTest(available=available):
                item = self.calculate([StockAmount("rice", Decimal(available), "meal")],
                                      ages=["adult", "adult"]).items[0]
                self.assertEqual(item.required_amount, 18)
                self.assertEqual((item.stock_amount, item.shortage_amount), expected)
                self.assertIsNone(item.stock_unknown_reasons)

    def test_missing_amount_keeps_both_totals_unknown_and_all_reasons(self):
        item = self.calculate([
            StockAmount("rice", Decimal("100"), "meal"),
            StockAmount("rice", None, None, "bulk_remaining"),
            StockAmount("rice", None, "meal", "conversion_pending"),
            StockAmount("rice", None, None, "bulk_remaining"),
        ]).items[0]
        self.assertIsNone(item.stock_amount)
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.stock_unknown_reasons, ("bulk_remaining", "conversion_pending"))

    def test_unknown_water_capacity_is_not_zero(self):
        item = self.calculate([StockAmount("water_item", None, None, "no_content_amount")]).items[1]
        self.assertEqual(item.required_amount, 36000)
        self.assertIsNone(item.stock_amount)
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.stock_unknown_reasons, ("no_content_amount",))

    def test_unit_mismatch_is_unknown_without_guessing_conversion(self):
        item = self.calculate([StockAmount("water_item", Decimal("2"), "L")]).items[1]
        self.assertIsNone(item.stock_amount)
        self.assertEqual(item.stock_unknown_reasons, ("unit_mismatch",))

    def test_confirmed_empty_inventory_and_zero_amount_are_known_zero(self):
        for stocks in ([], [StockAmount("rice", Decimal("0"), "meal")]):
            with self.subTest(stocks=stocks):
                item = self.calculate(stocks).items[0]
                self.assertEqual((item.stock_amount, item.shortage_amount), (0, 26))
                self.assertIsNone(item.stock_unknown_reasons)

    def test_zero_people_is_arithmetic_boundary_not_public_family_policy(self):
        result = self.calculate(ages=[])
        self.assertEqual(result.member_count, 0)
        self.assertEqual(result.total_portion, Decimal("0"))
        self.assertTrue(all(i.required_amount == i.shortage_amount == 0 for i in result.items))

    def test_zero_required_does_not_turn_unknown_stock_into_known_zero(self):
        item = self.calculate([StockAmount("rice", None, None, "bulk_remaining")],
                              ages=["infant"]).items[0]
        self.assertEqual(item.required_amount, 0)
        self.assertIsNone(item.stock_amount)
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.stock_unknown_reasons, ("bulk_remaining",))

    def test_infants_only_need_no_food_but_water(self):
        result = self.calculate(ages=["infant"])
        self.assertEqual([i.required_amount for i in result.items], [0, 9000])

    def test_seven_day_arithmetic_does_not_grant_access(self):
        result = self.calculate(days=7)
        self.assertEqual([i.required_amount for i in result.items], [59, 84000])

    def test_changed_master_codes_values_and_mapping_need_no_code_change(self):
        result = self.calculate([StockAmount("new_sub", Decimal("2.9"), "times")],
                                ages=["new_age"], groups=[group("new_group", "times", "1.5")],
                                portions=[("new_age", Decimal("0.6"))], mappings=[("new_sub", "new_group")])
        self.assertEqual(result.total_portion, Decimal("0.6"))
        item = result.items[0]
        self.assertEqual((item.stockpile_group_code, item.amount_unit, item.required_amount,
                          item.stock_amount, item.shortage_amount), ("new_group", "times", 3, 2, 1))

    def test_explicit_null_master_mapping_excludes_item(self):
        item = self.calculate([StockAmount("excluded", None, None, "conversion_pending")]).items[0]
        self.assertEqual(item.stock_amount, 0)

    def test_precision_is_local_and_does_not_change_caller_context(self):
        with localcontext() as context:
            context.prec = 4
            context.rounding = ROUND_DOWN
            context.traps[Inexact] = True
            before = (context.prec, context.rounding, context.flags.copy(), context.traps.copy())
            item = self.calculate([StockAmount("water_item", Decimal("998999990.01"), "ml")]).items[1]
            self.assertEqual(item.stock_amount, 998999990)
            self.assertEqual(before, (context.prec, context.rounding, context.flags.copy(), context.traps.copy()))

    def test_bigint_max_and_overflow(self):
        item = self.calculate([StockAmount("water_item", Decimal("9223372036854775807.99"), "ml")]).items[1]
        self.assertEqual(item.stock_amount, 9223372036854775807)
        with self.assertRaises(ValueError):
            self.calculate([StockAmount("water_item", Decimal("9223372036854775808"), "ml")])

    def test_confirmed_water_content_aggregates_above_integer_range(self):
        amount = calculate_stock_content(999, Decimal("999999.99"))
        self.assertEqual(amount, Decimal("998999990.01"))
        item = self.calculate([StockAmount("water_item", amount, "ml") for _ in range(3)]).items[1]
        self.assertEqual((item.stock_amount, item.shortage_amount), (2996999970, 0))
        item = self.calculate([StockAmount("water_item", Decimal("0.01"), "ml")]).items[1]
        self.assertEqual((item.stock_amount, item.shortage_amount), (0, 36000))
        self.assertIsNone(item.stock_unknown_reasons)

    def test_individually_valid_amounts_can_exceed_bigint_in_aggregate(self):
        with self.assertRaises(ValueError):
            self.calculate([StockAmount("water_item", Decimal("9223372036854775807"), "ml"),
                            StockAmount("water_item", Decimal("1"), "ml")])

    def test_precision_loss_is_rejected_instead_of_silently_changing_rounding(self):
        with self.assertRaises(ValueError):
            self.calculate([StockAmount("rice", Decimal("0.99999999999999999999999999999"), "meal"),
                            StockAmount("rice", Decimal("0.00000000000000000000000000002"), "meal")])

    def test_invalid_days(self):
        for days in (True, "3", Decimal("3"), 0, -1, 4, None):
            with self.subTest(days=days), self.assertRaises((TypeError, ValueError)):
                self.calculate(days=days)

    def test_invalid_member_input_or_unknown_age_does_not_default(self):
        for ages in (None, "adult", [None], [1], ["absent"]):
            with self.subTest(ages=ages), self.assertRaises((TypeError, ValueError)):
                self.calculate(ages=ages)

    def test_invalid_stock_type_and_unknown_subcategory_are_rejected(self):
        for stocks in (None, "rice", [{}], [StockAmount("absent", Decimal("1"), "meal")],
                       [StockAmount(None, Decimal("1"), "meal")]):
            with self.subTest(stocks=stocks), self.assertRaises((TypeError, ValueError)):
                self.calculate(stocks)

    def test_invalid_amounts_even_when_another_amount_is_unknown(self):
        for amount in (1, 1.5, "1", True, Decimal("-1"), Decimal("NaN"), Decimal("sNaN"),
                       Decimal("Infinity"), Decimal("-Infinity")):
            with self.subTest(amount=amount), self.assertRaises((TypeError, ValueError)):
                self.calculate([StockAmount("rice", None, None, "bulk_remaining"),
                                StockAmount("rice", amount, "meal")])

    def test_unknown_reason_pair_and_length(self):
        for value in (StockAmount("rice", None, None), StockAmount("rice", None, None, " "),
                      StockAmount("rice", None, None, "x" * 51), StockAmount("rice", None, None, 3),
                      StockAmount("rice", Decimal("1"), "meal", "unexpected"),
                      StockAmount("rice", Decimal("1"), None)):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                self.calculate([value])

    def test_invalid_or_missing_masters_are_not_empty_success(self):
        for groups in ([], [group(daily="0")], [group(daily="-1")], [group(daily="NaN")],
                       [group(unit="invalid")], [group(uses_age=1)], [group(), group()]):
            with self.subTest(groups=groups), self.assertRaises((TypeError, ValueError)):
                self.calculate(groups=groups)
        with self.assertRaises(ValueError):
            self.calculate(portions=[])
        with self.assertRaises(ValueError):
            self.calculate(portions=[("adult", Decimal("-1"))])
        with self.assertRaises(ValueError):
            self.calculate(mappings=[("rice", "missing_group")])

    def test_null_or_invalid_master_amounts_and_missing_references_fail(self):
        for daily in (None, 3, Decimal("Infinity")):
            rule = group()
            rule.daily_amount = daily
            with self.subTest(daily=daily), self.assertRaises((TypeError, ValueError)):
                self.calculate(groups=[rule])
        for portion in (None, 0.8, Decimal("NaN"), Decimal("Infinity")):
            with self.subTest(portion=portion), self.assertRaises((TypeError, ValueError)):
                self.calculate(portions=[("adult", portion)], ages=["adult"])
        with self.assertRaises(ValueError):
            self.calculate(portions=[("child", Decimal("0.8"))], ages=["adult"])
        with self.assertRaises(ValueError):
            self.calculate([StockAmount("rice", Decimal("1"), "meal")], mappings=[])

    def test_db_failure_propagates_without_empty_fallback_or_commit(self):
        self.db.execute.side_effect = OperationalError("test query", {}, Exception("test DB failure"))
        with self.assertRaises(OperationalError):
            self.service.calculate(member_age_codes=["adult"], days=3, stocks=[])
        self.db.commit.assert_not_called()
        self.db.rollback.assert_not_called()

    def test_late_master_query_failure_never_returns_partial_results(self):
        failure = OperationalError("test query", {}, Exception("test DB failure"))
        for responses in ([ [group()], failure ],
                          [ [group()], [("adult", Decimal("1"))], failure ]):
            with self.subTest(query=len(responses)):
                self.db.reset_mock()
                self.db.execute.side_effect = responses
                with self.assertRaises(OperationalError):
                    self.service.calculate(member_age_codes=["adult"], days=3, stocks=[])
                self.assertEqual(self.db.execute.call_count, len(responses))
                self.db.commit.assert_not_called()
                self.db.rollback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
