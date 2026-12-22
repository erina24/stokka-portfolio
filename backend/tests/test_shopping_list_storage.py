"""Internal shopping storage; synthetic fixtures on disposable PostgreSQL only."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal, Inexact, localcontext
import importlib
import os
from pathlib import Path
import threading
import unittest
from unittest import mock
from uuid import uuid4

from sqlalchemy import create_engine, delete, event, func, null, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from core.auth import CurrentUser
from core.errors import ApiException
from models import (FamilyMember, Household, ShoppingList, ShoppingListItem,
                    StockItem, StorageLocation, Subcategory, Unit, User)
from services.shopping_list_calculations import ShoppingListCalculationService, StockAmount


class ZeroStockPreparationTests(unittest.TestCase):
    def setUp(self):
        self.api = importlib.import_module("services.shopping_list_storage")

    def stock(self, **changes):
        values = dict(id="1", subcategory_code="future_sub", stockpile_group_code="future_group",
                      amount_unit="meal", quantity_type="count", quantity=0, remaining_level=None,
                      unit_code="bag", content_amount=None, content_unit=None, expires_on=None,
                      storage_location_code=None)
        return self.api.ShoppingStock(**{**values, **changes})

    def test_only_confirmed_zero_or_empty_is_normalized_without_guessing_capacity(self):
        for stock in (self.stock(), self.stock(quantity_type="bulk", quantity=None, remaining_level="empty")):
            self.assertEqual(self.api.confirmed_zero_amount(stock), StockAmount("future_sub", Decimal("0"), "meal"))

    def test_nonzero_unclassified_or_unmapped_stock_is_explicitly_pending(self):
        for changes in ({"quantity": 1}, {"quantity": False},
                        {"quantity_type": "bulk", "quantity": None, "remaining_level": "half"},
                        {"subcategory_code": None}, {"stockpile_group_code": None}, {"amount_unit": None}):
            with self.subTest(changes=changes), self.assertRaises(self.api.ShoppingListPreparationPending):
                self.api.confirmed_zero_amount(self.stock(**changes))

    def test_invalid_auth_and_days_do_not_open_a_session(self):
        factory = mock.Mock()
        service = self.api.ShoppingListService(factory)
        for user in (None, "uid", {"uid": "uid"}, CurrentUser("", None)):
            with self.subTest(user=user), self.assertRaises((TypeError, ValueError)):
                service.load_inputs(user)
        for days in (True, "3", 0, 4, None):
            with self.subTest(days=days), self.assertRaises((TypeError, ValueError)):
                service.get_saved(CurrentUser("synthetic", None), days)
        factory.assert_not_called()


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable TEST_DATABASE_URL")
class ShoppingListStorageDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config
        cls.engine = create_engine(make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql+psycopg"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]}):
            command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
        cls.factory = sessionmaker(cls.engine, autoflush=False, expire_on_commit=False)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.api = importlib.import_module("services.shopping_list_storage")
        self.service = self.api.ShoppingListService(self.factory)
        self.users = [CurrentUser("shopping-storage-" + uuid4().hex, None) for _ in range(2)]
        with Session(self.engine) as db:
            houses = [Household(), Household()]
            db.add_all(houses)
            db.flush()
            self.households = [house.id for house in houses]
            for user, house in zip(self.users, houses):
                db.add(User(firebase_uid=user.uid, household_id=house.id))
            for age in ("adult", "preschool", "infant"):
                db.add(FamilyMember(household_id=houses[0].id, age_group=age))
            db.add(FamilyMember(household_id=houses[1].id, age_group="adult"))
            self.water = db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
            self.noodles = db.scalar(select(Subcategory).where(Subcategory.code == "dried_noodles"))
            self.unit = db.scalar(select(Unit.id).where(Unit.code == "bag"))
            fridge = db.scalar(select(StorageLocation.id).where(StorageLocation.code == "fridge"))
            self.zero = self.stock(db, houses[0].id, self.water, quantity=0, expires_on=None,
                                   expiry_precision=null(), expiry_type=null())
            self.empty = self.stock(db, houses[0].id, self.noodles, quantity_type="bulk", quantity=None,
                                    remaining_level="empty", unit_id=None, expires_on=None,
                                    expiry_precision=null(), expiry_type=null())
            self.expired = self.stock(db, houses[0].id, self.water, expires_on=date(2020, 1, 1))
            self.cold = self.stock(db, houses[0].id, self.water, storage_location_id=fridge)
            self.unclassified = self.stock(db, houses[0].id, self.water, subcategory_id=None)
            self.foreign = self.stock(db, houses[1].id, self.water, quantity=99)
            db.commit()
        self.addCleanup(self.cleanup_households)

    def stock(self, db, household_id, minor, **changes):
        item = StockItem(**dict(household_id=household_id, name="テスト専用食品", category_id=minor.category_id,
                               subcategory_id=minor.id, quantity_type="count", quantity=1, unit_id=self.unit,
                               expires_on=date(2030, 1, 1)))
        for key, value in changes.items():
            setattr(item, key, value)
        db.add(item)
        db.flush()
        return str(item.id)

    def cleanup_households(self):
        with Session(self.engine) as db:
            db.execute(delete(Household).where(Household.id.in_(self.households)))
            db.commit()

    def calculation(self, *, user=None, days=3, water="12000", reason=None):
        inputs = self.service.load_inputs(user or self.users[0])
        amount = None if reason else Decimal(water)
        with self.factory() as db:
            return ShoppingListCalculationService(db).calculate(
                member_age_codes=inputs.member_age_codes, days=days,
                stocks=[StockAmount("drinking_water", amount, "ml", reason)])

    def test_inputs_are_household_scoped_and_do_not_decide_pending_filters(self):
        first, second = [self.service.load_inputs(user) for user in self.users]
        self.assertEqual(first.member_age_codes, ("adult", "preschool", "infant"))
        self.assertEqual(second.member_age_codes, ("adult",))
        self.assertEqual({stock.id for stock in first.stocks},
                         {self.zero, self.empty, self.expired, self.cold, self.unclassified})
        self.assertEqual([stock.id for stock in second.stocks], [self.foreign])
        by_id = {stock.id: stock for stock in first.stocks}
        self.assertIsNone(by_id[self.zero].expires_on)
        self.assertEqual(by_id[self.expired].expires_on, date(2020, 1, 1))
        self.assertEqual(by_id[self.cold].storage_location_code, "fridge")
        self.assertIsNone(by_id[self.unclassified].subcategory_code)
        self.assertIsNone(by_id[self.cold].content_amount)

    def test_confirmed_zero_fixture_connects_existing_calculation_and_storage(self):
        # This fixture contains ONLY confirmed zero/empty items, not a live filtering policy.
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.id.in_([int(self.expired), int(self.cold), int(self.unclassified)])))
            db.commit()
        inputs = self.service.load_inputs(self.users[0])
        measurements = [self.api.confirmed_zero_amount(stock) for stock in inputs.stocks]
        with self.factory() as db:
            result = ShoppingListCalculationService(db).calculate(member_age_codes=inputs.member_age_codes,
                                                                  days=3, stocks=measurements)
        saved = self.service.save_calculation(self.users[0], result)
        self.assertEqual(saved.calculation, result)
        self.assertEqual(self.service.get_saved(self.users[0], 3), saved)
        self.assertEqual(next(i for i in result.items if i.stockpile_group_code == "water").required_amount, 27000)

    def test_save_reload_days_households_id_and_calculated_at(self):
        self.assertIsNone(self.service.get_saved(self.users[0], 3))
        first = self.service.save_calculation(self.users[0], self.calculation())
        self.assertIsInstance(first.id, str)
        self.assertIsNotNone(first.calculated_at.tzinfo)
        self.assertIsNone(self.service.get_saved(self.users[1], 3))
        self.service.save_calculation(self.users[1], self.calculation(user=self.users[1], water="2"))
        self.service.save_calculation(self.users[0], self.calculation(days=7))
        updated = self.service.save_calculation(self.users[0], self.calculation(water="22000"))
        self.assertEqual(updated.id, first.id)
        self.assertGreater(updated.calculated_at, first.calculated_at)
        self.assertEqual(self.service.get_saved(self.users[0], 3), updated)
        self.assertIsNotNone(self.service.get_saved(self.users[0], 7))
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(ShoppingList).where(
                ShoppingList.household_id == self.households[0])), 2)

    def test_single_unknown_reason_survives_then_clears_when_stock_becomes_known(self):
        result = self.calculation(reason="no_content_amount")
        saved = self.service.save_calculation(self.users[0], result)
        self.assertEqual(self.service.get_saved(self.users[0], 3).calculation, result)
        with Session(self.engine) as db:
            item = db.get(ShoppingListItem, (int(saved.id), "water"))
            self.assertEqual((item.stock_amount, item.shortage_amount, item.stock_unknown_reasons),
                             (None, None, ["no_content_amount"]))
        self.service.save_calculation(self.users[0], self.calculation())
        with Session(self.engine) as db:
            self.assertEqual(db.get(ShoppingListItem, (int(saved.id), "water")).stock_unknown_reasons, [])

    def test_invalid_or_pending_results_never_replace_saved_data(self):
        result = self.calculation()
        saved = self.service.save_calculation(self.users[0], result)
        water_index = next(i for i, item in enumerate(result.items) if item.stockpile_group_code == "water")
        def changed_item(**changes):
            items = list(result.items)
            items[water_index] = replace(items[water_index], **changes)
            return replace(result, items=tuple(items))
        invalid = [replace(result, days=True), replace(result, member_count=True),
                   replace(result, total_portion=Decimal("1.85")), replace(result, items=result.items[:-1]),
                   replace(result, items=result.items + (result.items[0],)),
                   changed_item(required_amount=-1), changed_item(stock_amount=2**63),
                   changed_item(stock_amount=True), changed_item(shortage_amount=0),
                   changed_item(amount_unit="meal"),
                   changed_item(stock_amount=None, shortage_amount=None, stock_unknown_reasons=None),
                   changed_item(stock_amount=None, shortage_amount=None,
                                stock_unknown_reasons=("bulk_remaining", "bulk_remaining"))]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError, self.api.ShoppingListPreparationPending)):
                self.service.save_calculation(self.users[0], value)
            self.assertEqual(self.service.get_saved(self.users[0], 3), saved)

    def test_changed_family_and_other_household_calculation_are_not_silently_saved(self):
        result = self.calculation()
        with self.assertRaises(self.api.ShoppingListPreparationPending):
            self.service.save_calculation(self.users[1], result)
        with Session(self.engine) as db:
            member = db.scalar(select(FamilyMember).where(FamilyMember.household_id == self.households[0],
                                                          FamilyMember.age_group == "preschool"))
            member.age_group = "adult"
            db.commit()
        with self.assertRaises(self.api.ShoppingListPreparationPending):
            self.service.save_calculation(self.users[0], result)
        self.assertIsNone(self.service.get_saved(self.users[0], 3))

    def test_uninitialized_account_is_not_created(self):
        user = CurrentUser("absent-" + uuid4().hex, None)
        for operation in (lambda: self.service.load_inputs(user), lambda: self.service.get_saved(user, 3),
                          lambda: self.service.save_calculation(user, self.calculation())):
            with self.assertRaises(ApiException) as caught:
                operation()
            self.assertEqual((caught.exception.status_code, caught.exception.code), (404, "ACCOUNT_NOT_INITIALIZED"))

    def test_real_db_constraint_failure_rolls_back_parent_and_all_items(self):
        result = self.calculation()
        invalid = replace(result, items=(replace(result.items[0], required_amount=-1), *result.items[1:]))
        for existing in (False, True):
            before = self.service.save_calculation(self.users[0], result) if existing else None
            with mock.patch.object(self.service, "_validate_calculation"), self.assertRaises(IntegrityError):
                self.service.save_calculation(self.users[0], invalid)
            self.assertEqual(self.service.get_saved(self.users[0], 3), before)

    def test_failure_after_writes_keeps_previous_parent_items_and_timestamp(self):
        result = self.calculation()
        before = self.service.save_calculation(self.users[0], result)
        with mock.patch.object(self.service, "_read_saved", side_effect=RuntimeError("synthetic failure")), \
                self.assertRaises(RuntimeError):
            self.service.save_calculation(self.users[0], self.calculation(water="21000"))
        self.assertEqual(self.service.get_saved(self.users[0], 3), before)

    def test_decimal_context_is_not_changed_by_storage_validation(self):
        result = self.calculation()
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            before = (context.prec, context.traps.copy(), context.flags.copy())
            self.service.save_calculation(self.users[0], result)
            self.assertEqual((context.prec, context.traps, context.flags), before)

    def test_concurrent_first_saves_are_serialized_without_duplicate_or_mixed_items(self):
        first_result, second_result = self.calculation(water="11000"), self.calculation(water="22000")
        peer = CurrentUser("same-household-" + uuid4().hex, None)
        with Session(self.engine) as db:
            db.add(User(firebase_uid=peer.uid, household_id=self.households[0]))
            db.commit()
        first_writing, second_locking, release = (threading.Event() for _ in range(3))
        first_thread = [None]
        def pause_first(_connection, _cursor, statement, *_args):
            if threading.get_ident() == first_thread[0] and statement.startswith("INSERT INTO shopping_list_items"):
                first_writing.set()
                if not release.wait(5):
                    raise AssertionError("Test writer was not released")
            elif (threading.get_ident() != first_thread[0] and "FROM households" in statement
                  and "FOR NO KEY UPDATE" in statement):
                second_locking.set()
        def save_first():
            first_thread[0] = threading.get_ident()
            return self.service.save_calculation(self.users[0], first_result)
        event.listen(self.engine, "before_cursor_execute", pause_first)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(save_first)
                try:
                    self.assertTrue(first_writing.wait(5))
                    second = pool.submit(self.service.save_calculation, peer, second_result)
                    self.assertTrue(second_locking.wait(5))
                    self.assertFalse(second.done())
                finally:
                    release.set()
                one, two = first.result(timeout=5), second.result(timeout=5)
            self.assertEqual(one.id, two.id)
            self.assertEqual(self.service.get_saved(self.users[0], 3).calculation, second_result)
            with Session(self.engine) as db:
                self.assertEqual(db.scalar(select(func.count()).select_from(ShoppingList).where(
                    ShoppingList.household_id == self.households[0], ShoppingList.days == 3)), 1)
                self.assertEqual(db.scalar(select(func.count()).select_from(ShoppingListItem).where(
                    ShoppingListItem.shopping_list_id == int(one.id))), len(second_result.items))
        finally:
            release.set()
            event.remove(self.engine, "before_cursor_execute", pause_first)

    def test_reader_waits_for_complete_parent_and_item_replacement(self):
        old = self.service.save_calculation(self.users[0], self.calculation())
        updated = self.calculation(water="22000")
        peer = CurrentUser("reading-peer-" + uuid4().hex, None)
        with Session(self.engine) as db:
            db.add(User(firebase_uid=peer.uid, household_id=self.households[0]))
            db.commit()
        writing, reading, release = (threading.Event() for _ in range(3))
        writer_thread = [None]
        def pause_write(_connection, _cursor, statement, *_args):
            if threading.get_ident() == writer_thread[0] and statement.startswith("INSERT INTO shopping_list_items"):
                writing.set()
                if not release.wait(5):
                    raise AssertionError("Test writer was not released")
            elif threading.get_ident() != writer_thread[0] and "FROM households" in statement and "FOR SHARE" in statement:
                reading.set()
        def save():
            writer_thread[0] = threading.get_ident()
            return self.service.save_calculation(self.users[0], updated)
        event.listen(self.engine, "before_cursor_execute", pause_write)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                writer = pool.submit(save)
                try:
                    self.assertTrue(writing.wait(5))
                    reader = pool.submit(self.service.get_saved, peer, 3)
                    self.assertTrue(reading.wait(5))
                    self.assertFalse(reader.done())
                finally:
                    release.set()
                self.assertEqual(reader.result(timeout=5), writer.result(timeout=5))
            self.assertEqual(self.service.get_saved(self.users[0], 3).id, old.id)
        finally:
            release.set()
            event.remove(self.engine, "before_cursor_execute", pause_write)

    def test_raw_inventory_calculation_distinguishes_zero_unknown_excluded_and_classification(self):
        result = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
        states = {entry.stock_id: (entry.status, entry.reason) for entry in result.stocks}
        self.assertEqual(states[self.zero], ("zero", None))
        self.assertEqual(states[self.empty], ("zero", None))
        self.assertEqual(states[self.expired], ("excluded", "expired"))
        self.assertEqual(states[self.cold], ("unknown", "no_content_amount"))
        self.assertEqual(states[self.unclassified], ("classification_unknown", "missing_subcategory"))
        self.assertNotIn(self.foreign, states)
        # 12/4-5 agreement: calculate classifiable stock; return classification separately.
        self.assertIsNotNone(result.calculation)
        self.assertIsNone(self.service.get_saved(self.users[0], 3))

    def test_selected_counts_and_water_connect_to_existing_calculation_save_and_read(self):
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.id == int(self.unclassified)))
            cold = db.get(StockItem, int(self.cold))
            cold.quantity, cold.content_amount, cold.content_unit = 2, Decimal("1500.25"), "ml"
            cold.expires_on = date(2026, 12, 2)  # Expiry day counts.
            freezer = db.scalar(select(StorageLocation.id).where(StorageLocation.code == "freezer"))
            egg = db.scalar(select(Subcategory).where(Subcategory.code == "eggs"))
            veg = db.scalar(select(Subcategory).where(Subcategory.code == "frozen_vegetables"))
            self.stock(db, self.households[0], egg, quantity=3, storage_location_id=freezer)
            self.stock(db, self.households[0], veg, quantity=2, storage_location_id=freezer)
            db.commit()
        prepared = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
        result = prepared.calculation
        by_group = {item.stockpile_group_code: item for item in result.items}
        self.assertEqual((result.member_count, result.total_portion), (3, Decimal("1.8")))
        self.assertEqual((by_group["water"].required_amount, by_group["water"].stock_amount,
                          by_group["water"].shortage_amount), (27000, 3000, 24000))
        self.assertEqual(by_group["main_dish"].stock_amount, 3)
        self.assertEqual(by_group["side_dish"].stock_amount, 2)
        saved = self.service.save_calculation(self.users[0], result)
        self.assertEqual(self.service.get_saved(self.users[0], 3), saved)
        self.assertIsNone(self.service.get_saved(self.users[1], 3))

    def test_empty_inventory_and_unknown_capacity_remain_different(self):
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0]))
            db.commit()
        empty = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
        self.assertEqual(empty.stocks, ())
        self.assertTrue(all(item.stock_amount == 0 for item in empty.calculation.items))
        with Session(self.engine) as db:
            water = db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
            self.stock(db, self.households[0], water)
            db.commit()
        unknown = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
        water = next(item for item in unknown.calculation.items if item.stockpile_group_code == "water")
        self.assertEqual((water.stock_amount, water.shortage_amount, water.stock_unknown_reasons),
                         (None, None, ("no_content_amount",)))
        saved = self.service.save_calculation(self.users[0], unknown.calculation)
        self.assertEqual(self.service.get_saved(self.users[0], 3), saved)

    def test_master_mapping_updates_are_used_without_fixed_classification_codes(self):
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0]))
            sauce = db.scalar(select(Subcategory).where(Subcategory.code == "pasta_sauce"))
            stock_id = self.stock(db, self.households[0], sauce, quantity=4)
            db.commit()
        excluded = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
        self.assertEqual((excluded.stocks[0].status, excluded.stocks[0].reason), ("excluded", "group_not_targeted"))
        with Session(self.engine) as db:
            sauce = db.scalar(select(Subcategory).where(Subcategory.code == "pasta_sauce"))
            previous = sauce.stockpile_group_code
            sauce.stockpile_group_code = "side_dish"
            db.commit()
        try:
            included = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
            self.assertEqual((included.stocks[0].stock_id, included.stocks[0].status), (stock_id, "known"))
            self.assertEqual(next(i for i in included.calculation.items if i.stockpile_group_code == "side_dish")
                             .stock_amount, 4)
        finally:
            with Session(self.engine) as db:
                db.scalar(select(Subcategory).where(Subcategory.code == "pasta_sauce")).stockpile_group_code = previous
                db.commit()

    def test_multiple_unknown_reasons_are_preserved_in_saved_result(self):
        saved = self.service.save_calculation(self.users[0], self.calculation())
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.id == int(self.unclassified)))
            water = db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
            self.stock(db, self.households[0], water, content_amount=Decimal("500"), content_unit="g")
            db.commit()
        prepared = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
        water = next(i for i in prepared.calculation.items if i.stockpile_group_code == "water")
        self.assertEqual(water.stock_unknown_reasons, ("no_content_amount", "unit_mismatch"))
        updated = self.service.save_calculation(self.users[0], prepared.calculation)
        self.assertEqual(self.service.get_saved(self.users[0], 3), updated)
        self.assertEqual(updated.id, saved.id)
        self.assertEqual(updated.calculation, prepared.calculation)

    def test_calculation_is_read_only_and_requires_initialized_authenticated_account(self):
        statements = []
        def capture(_conn, _cursor, statement, *_args):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 2))
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertTrue(statements)
        self.assertTrue(all(sql.lstrip().startswith("SELECT ") for sql in statements))
        with self.assertRaises(ApiException) as caught:
            self.service.calculate_from_inventory(CurrentUser("missing-synthetic", None), 3,
                                                   as_of=date(2026, 12, 2))
        self.assertEqual(caught.exception.code, "ACCOUNT_NOT_INITIALIZED")
