"""Real master reads on opt-in disposable PostgreSQL; no household inventory query."""

from decimal import Decimal
import os
from pathlib import Path
import unittest
from unittest import mock

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from models import AgeGroup, Category, StockpileGroup, Subcategory
from services.shopping_list_calculations import ShoppingListCalculationService, StockAmount


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class ShoppingListCalculationDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config

        cls.engine = create_engine(make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg"))
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(config, "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.service = ShoppingListCalculationService(self.db)

    def calculate(self, stocks=()):
        return self.service.calculate(member_age_codes=["adult", "adult", "preschool", "infant"],
                                      days=3, stocks=stocks)

    def test_real_master_formula_units_and_order(self):
        result = self.calculate([StockAmount("drinking_water", Decimal("12000.99"), "ml")])
        expected_groups = self.db.scalars(select(StockpileGroup).order_by(
            StockpileGroup.sort_order, StockpileGroup.code)).all()
        self.assertEqual([i.stockpile_group_code for i in result.items], [g.code for g in expected_groups])
        by_code = {i.stockpile_group_code: i for i in result.items}
        self.assertEqual((result.member_count, result.total_portion), (4, Decimal("2.8")))
        self.assertEqual((by_code["water"].required_amount, by_code["water"].stock_amount,
                          by_code["water"].shortage_amount), (36000, 12000, 24000))
        self.assertEqual(by_code["staple"].required_amount, 26)

    def test_dynamic_groups_age_codes_subcategory_mapping_and_unit(self):
        category = self.db.scalar(select(Category).order_by(Category.id))
        self.db.add_all([
            AgeGroup(code="future_age", name="新しい係数", portion=Decimal("0.6")),
            StockpileGroup(code="future_group", name="新しい基準", daily_amount=Decimal("1.5"),
                           amount_unit="times", uses_age_portion=True, sort_order=-1),
        ])
        self.db.flush()
        self.db.add(Subcategory(code="future_sub", name="新しい小分類", category_id=category.id,
                                stockpile_group_code="future_group"))
        self.db.flush()
        result = self.service.calculate(member_age_codes=["future_age"], days=3,
                                        stocks=[StockAmount("future_sub", Decimal("2.9"), "times")])
        item = result.items[0]
        self.assertEqual((item.stockpile_group_code, item.required_amount,
                          item.stock_amount, item.shortage_amount), ("future_group", 3, 2, 1))

    def test_master_changes_are_reflected_without_service_cache(self):
        before = self.calculate()
        group = self.db.get(StockpileGroup, "staple")
        group.daily_amount = Decimal("4.1")
        self.db.get(AgeGroup, "preschool").portion = Decimal("0.5")
        self.db.flush()
        after = self.calculate()
        self.assertNotEqual(before.total_portion, after.total_portion)
        item = next(i for i in after.items if i.stockpile_group_code == "staple")
        self.assertEqual(item.required_amount, 31)  # ceil(4.1 * 2.5 * 3)

    def test_null_mapping_and_unknown_amount_follow_db_not_fixed_codes(self):
        water_subcategory = self.db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
        water_subcategory.stockpile_group_code = None
        self.db.flush()
        result = self.calculate([StockAmount("drinking_water", None, None, "no_content_amount")])
        self.assertEqual(next(i for i in result.items if i.stockpile_group_code == "water").stock_amount, 0)
        water_subcategory.stockpile_group_code = "side_dish"
        self.db.flush()
        result = self.calculate([StockAmount("drinking_water", None, None, "conversion_pending")])
        item = next(i for i in result.items if i.stockpile_group_code == "side_dish")
        self.assertIsNone(item.stock_amount)
        self.assertIsNone(item.shortage_amount)
        self.assertEqual(item.stock_unknown_reasons, ("conversion_pending",))

    def test_unmapped_future_stock_code_is_rejected_without_category_fallback(self):
        with self.assertRaises(ValueError):
            self.calculate([StockAmount("not_registered", Decimal("1"), "meal")])

    def test_service_reads_only_shared_masters_and_does_not_autoflush_pending_writes(self):
        pending = AgeGroup(code="unflushed_age", name="未保存", portion=Decimal("1"))
        self.db.add(pending)
        statements = []

        def capture(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            self.calculate()
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertEqual(len(statements), 3)
        for statement in statements:
            self.assertTrue(statement.lstrip().startswith("SELECT "))
            self.assertNotIn("household", statement)
            self.assertNotIn("stock_items", statement)
            self.assertNotIn("shopping_list", statement)
        self.assertIn(pending, self.db.new)
        self.assertTrue(self.db.in_transaction())

    def test_reading_does_not_overwrite_unflushed_master_edits_in_caller_session(self):
        group = self.db.get(StockpileGroup, "staple")
        group.daily_amount = Decimal("99")
        result = self.calculate()
        item = next(i for i in result.items if i.stockpile_group_code == "staple")
        self.assertEqual(item.required_amount, 26)  # Read DB state without flushing the pending 99.
        self.assertEqual(group.daily_amount, Decimal("99"))
        self.assertIn(group, self.db.dirty)


if __name__ == "__main__":
    unittest.main()
