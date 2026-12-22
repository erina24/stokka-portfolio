"""12/2-approved raw-stock selection/conversion; no public or billing contract."""

from datetime import date, datetime
from decimal import Decimal, Inexact, localcontext
import importlib
import unittest
from unittest import mock

from core.auth import CurrentUser
from services.shopping_list_calculations import StockAmount
from services.shopping_list_storage import ShoppingStock


AS_OF = date(2026, 12, 2)


def raw_stock(**changes):
    values = dict(id="1", subcategory_code="future_sub", stockpile_group_code="future_group",
                  amount_unit="meal", quantity_type="count", quantity=3, remaining_level=None,
                  unit_code="bag", content_amount=None, content_unit=None, expires_on=AS_OF,
                  storage_location_code=None)
    return ShoppingStock(**(values | changes))


class ShoppingListInventoryTests(unittest.TestCase):
    def setUp(self):
        self.api = importlib.import_module("services.shopping_list_storage")

    def prepare(self, stock, **changes):
        return self.api.prepare_shopping_stocks((stock,), as_of=changes.get("as_of", AS_OF))[0]

    def test_one_count_is_one_meal_or_time_using_master_unit(self):
        for unit in ("meal", "times"):
            prepared = self.prepare(raw_stock(amount_unit=unit, content_amount=Decimal("200"), content_unit="g"))
            self.assertEqual(prepared.status, "known")
            self.assertEqual(prepared.measurement, StockAmount("future_sub", Decimal("3"), unit))

    def test_zero_and_bulk_empty_are_exact_zero_even_without_capacity_or_expiry(self):
        for changes in (dict(quantity=0, expires_on=None),
                        dict(quantity_type="bulk", quantity=None, unit_code=None, remaining_level="empty",
                             expires_on=None)):
            for unit in ("ml", "meal", "times"):
                with self.subTest(changes=changes, unit=unit):
                    prepared = self.prepare(raw_stock(**changes, amount_unit=unit))
                    self.assertEqual(prepared.status, "zero")
                    self.assertEqual(prepared.measurement.amount, Decimal("0"))
                    self.assertIsNone(prepared.measurement.unknown_reason)

    def test_water_uses_registered_ml_per_count_and_never_adds_recipe_water(self):
        prepared = self.prepare(raw_stock(amount_unit="ml", quantity=2,
                                          content_amount=Decimal("1500.25"), content_unit="ml"))
        self.assertEqual(prepared.measurement, StockAmount("future_sub", Decimal("3000.50"), "ml"))

    def test_water_capacity_unknown_or_g_cannot_be_guessed(self):
        for changes, reason in (({}, "no_content_amount"),
                                (dict(content_amount=Decimal("500"), content_unit="g"), "unit_mismatch")):
            with self.subTest(changes=changes):
                prepared = self.prepare(raw_stock(amount_unit="ml", **changes))
                self.assertEqual((prepared.status, prepared.reason), ("unknown", reason))
                self.assertIsNone(prepared.measurement.amount)
                self.assertEqual(prepared.measurement.unknown_reason, reason)

    def test_nonempty_bulk_is_unknown_without_unagreed_remaining_ratios(self):
        for level in ("full", "half", "low"):
            for unit in ("meal", "ml"):
                prepared = self.prepare(raw_stock(quantity_type="bulk", quantity=None, unit_code=None,
                                                  remaining_level=level, amount_unit=unit,
                                                  content_amount=Decimal("1000"), content_unit="ml"))
                self.assertEqual((prepared.status, prepared.reason), ("unknown", "bulk_remaining"))
                self.assertIsNone(prepared.measurement.amount)

    def test_expiry_day_is_included_and_previous_day_is_excluded(self):
        expired = self.prepare(raw_stock(expires_on=date(2026, 12, 1)))
        self.assertEqual((expired.status, expired.reason, expired.measurement), ("excluded", "expired", None))
        self.assertEqual(self.prepare(raw_stock(expires_on=AS_OF)).status, "known")
        self.assertEqual(self.prepare(raw_stock(expires_on=date(2026, 12, 3))).status, "known")

    def test_fridge_freezer_and_future_locations_do_not_change_master_group(self):
        for location in (None, "fridge", "freezer", "future_location"):
            self.assertEqual(self.prepare(raw_stock(storage_location_code=location)).measurement.amount, Decimal("3"))

    def test_classification_unknown_is_distinct_from_explicitly_excluded_group(self):
        unknown = self.prepare(raw_stock(subcategory_code=None, stockpile_group_code=None, amount_unit=None))
        self.assertEqual((unknown.status, unknown.reason, unknown.measurement),
                         ("classification_unknown", "missing_subcategory", None))
        excluded = self.prepare(raw_stock(stockpile_group_code=None, amount_unit=None))
        self.assertEqual((excluded.status, excluded.reason, excluded.measurement),
                         ("excluded", "group_not_targeted", None))
        expired = self.prepare(raw_stock(subcategory_code=None, stockpile_group_code=None,
                                         amount_unit=None, expires_on=date(2026, 12, 1)))
        self.assertEqual((expired.status, expired.reason), ("excluded", "expired"))

    def test_classification_and_unknown_amount_are_not_hidden_for_zero_inventory(self):
        prepared = self.prepare(raw_stock(quantity=0, expires_on=None, subcategory_code=None,
                                          stockpile_group_code=None, amount_unit=None))
        self.assertEqual(prepared.status, "classification_unknown")
        self.assertIsNone(prepared.measurement)

    def test_upper_bound_conversion_retains_precision_and_caller_context(self):
        stock = raw_stock(quantity=999, amount_unit="ml", content_amount=Decimal("999999.99"), content_unit="ml")
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            before = (context.prec, context.traps.copy(), context.flags.copy())
            prepared = self.prepare(stock)
            self.assertEqual(prepared.measurement.amount, Decimal("998999990.01"))
            self.assertEqual((context.prec, context.traps, context.flags), before)

    def test_invalid_raw_values_do_not_become_zero_unknown_or_silently_excluded(self):
        invalid = (dict(quantity=True), dict(quantity=-1), dict(quantity=1000), dict(quantity="3"),
                   dict(quantity_type="future"), dict(remaining_level="half"), dict(unit_code=None),
                   dict(quantity_type="bulk", quantity=None, unit_code=None, remaining_level="some"),
                   dict(content_amount=Decimal("10")), dict(content_unit="ml"),
                   dict(content_amount=10, content_unit="ml"),
                   dict(content_amount=Decimal("NaN"), content_unit="ml"),
                   dict(content_amount=Decimal("0"), content_unit="ml"),
                   dict(content_amount=Decimal("1000000"), content_unit="ml"),
                   dict(content_amount=Decimal("0.001"), content_unit="ml"),
                   dict(content_amount=Decimal("5"), content_unit="L"),
                   dict(expires_on=None), dict(expires_on=datetime(2026, 12, 2)),
                   dict(amount_unit="kg"), dict(id=""))
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises((TypeError, ValueError)):
                self.prepare(raw_stock(**changes))

    def test_invalid_collection_reference_date_and_duplicate_ids(self):
        for stocks in (None, "stock", [None], [raw_stock(), raw_stock()]):
            with self.subTest(stocks=stocks), self.assertRaises((TypeError, ValueError)):
                self.api.prepare_shopping_stocks(stocks, as_of=AS_OF)
        for as_of in (None, "2026-12-02", datetime(2026, 12, 2)):
            with self.subTest(as_of=as_of), self.assertRaises((TypeError, ValueError)):
                self.api.prepare_shopping_stocks((), as_of=as_of)
        self.assertEqual(self.api.prepare_shopping_stocks((), as_of=AS_OF), ())

    def test_each_stock_keeps_its_id_and_independent_reason(self):
        data = (raw_stock(id="1", amount_unit="ml"),
                raw_stock(id="2", amount_unit="ml", content_amount=Decimal("1"), content_unit="g"),
                raw_stock(id="3", quantity=0, expires_on=None))
        prepared = self.api.prepare_shopping_stocks(data, as_of=AS_OF)
        self.assertEqual([(entry.stock_id, entry.status, entry.reason) for entry in prepared],
                         [("1", "unknown", "no_content_amount"), ("2", "unknown", "unit_mismatch"),
                          ("3", "zero", None)])

    def test_same_numeric_stock_id_with_leading_zero_is_not_counted_twice(self):
        stocks = tuple(raw_stock(id=stock_id, amount_unit="ml", content_amount=Decimal("500"), content_unit="ml")
                       for stock_id in ("1", "01"))
        with self.assertRaises(ValueError):
            self.api.prepare_shopping_stocks(stocks, as_of=AS_OF)

    def test_invalid_auth_days_and_reference_date_do_not_open_session(self):
        factory = mock.Mock()
        service = self.api.ShoppingListService(factory)
        for changes in (dict(user=None), dict(days=True), dict(days=4), dict(as_of=None)):
            values = dict(user=CurrentUser("synthetic", None), days=3, as_of=AS_OF) | changes
            with self.subTest(changes=changes), self.assertRaises((TypeError, ValueError)):
                service.calculate_from_inventory(**values)
        factory.assert_not_called()
