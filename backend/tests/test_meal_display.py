from decimal import Decimal
import unittest
from unittest import mock

from sqlalchemy.exc import SQLAlchemyError

from services.meal_display import (MissingUnitMasterError, format_decimal, format_quantity,
                                   format_shortage_quantity, load_unit_names, meal_display_name)


class MealDisplayTests(unittest.TestCase):
    def test_meal_codes_have_japanese_display_names(self):
        self.assertEqual(
            [meal_display_name(code) for code in ('breakfast', 'lunch', 'dinner')],
            ['朝食', '昼食', '夕食'])

    def test_decimal_display_trims_only_fractional_trailing_zeroes(self):
        self.assertEqual(format_decimal(Decimal('3.000')), '3')
        self.assertEqual(format_decimal(Decimal('3.600')), '3.6')
        self.assertEqual(format_decimal(Decimal('1.080')), '1.08')
        self.assertEqual(format_quantity(Decimal('3.600'), '缶'), '3.6缶')

    def test_shortage_count_units_ceil_at_integer_boundaries(self):
        labels = {'bag': '袋', 'can': '缶', 'piece': '個'}
        cases = (
            (Decimal('3.6'), 'bag', '4袋'),
            (Decimal('1.08'), 'can', '2缶'),
            (Decimal('1.8'), 'piece', '2個'),
            (Decimal('2.000'), 'can', '2缶'),
            (Decimal('2.00001'), 'can', '3缶'),
            (Decimal('4'), 'bag', '4袋'),
        )
        for amount, unit_code, expected in cases:
            with self.subTest(amount=amount, unit_code=unit_code):
                self.assertEqual(format_shortage_quantity(amount, unit_code, labels), expected)

    def test_shortage_measurement_units_keep_fractional_values(self):
        labels = {'g': 'g', 'ml': 'ml'}
        self.assertEqual(format_shortage_quantity(Decimal('1.080'), 'g', labels), '1.08g')
        self.assertEqual(format_shortage_quantity(Decimal('3.600'), 'ml', labels), '3.6ml')

    def test_missing_unit_master_and_database_failure_are_distinct(self):
        db = mock.Mock()
        db.execute.return_value.all.return_value = [('can', '缶')]

        with self.assertRaises(MissingUnitMasterError) as missing:
            load_unit_names(db, {'bag', 'can'})
        self.assertEqual(missing.exception.unit_codes, frozenset({'bag'}))

        db.execute.side_effect = SQLAlchemyError('synthetic database failure')
        with self.assertRaises(SQLAlchemyError):
            load_unit_names(db, {'can'})
