"""Public shopping API and lossless storage on disposable PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
import threading

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import importlib
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from core import auth
from models import FamilyMember, Household, ShoppingListItem, StockItem, Subcategory
from tests import test_shopping_list_storage as fixtures


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class ShoppingListsDatabaseTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.ShoppingListStorageDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.ShoppingListStorageDatabaseTests.tearDownClass.__func__)
    stock = fixtures.ShoppingListStorageDatabaseTests.stock
    cleanup_households = fixtures.ShoppingListStorageDatabaseTests.cleanup_households
    calculation = fixtures.ShoppingListStorageDatabaseTests.calculation

    def setUp(self):
        fixtures.ShoppingListStorageDatabaseTests.setUp(self)

    def test_multiple_reasons_and_partial_classification_are_persisted(self):
        with Session(self.engine) as db:
            water = db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
            self.stock(db, self.households[0], water, quantity_type="bulk", quantity=None,
                       remaining_level="half", unit_id=None)
            self.stock(db, self.households[0], water, content_amount=Decimal("100"), content_unit="g")
            db.commit()
        prepared = self.service.calculate_from_inventory(self.users[0], 3, as_of=date(2026, 12, 5))
        self.assertIsNotNone(prepared.calculation)
        saved = self.service.save_calculation(self.users[0], prepared.calculation,
                                              unclassified_stock_ids=(self.unclassified,))
        self.assertEqual(saved, self.service.get_saved(self.users[0], 3))
        item = next(x for x in saved.calculation.items if x.stockpile_group_code == "water")
        self.assertEqual(item.stock_unknown_reasons, ("no_content_amount", "bulk_remaining", "unit_mismatch"))
        self.assertIsNone(item.stock_amount)
        self.assertEqual([x.stock_id for x in saved.unclassified_stocks], [self.unclassified])
        with Session(self.engine) as db:
            self.assertEqual(db.get(ShoppingListItem, (int(saved.id), "water")).stock_unknown_reasons,
                             list(item.stock_unknown_reasons))

    def test_foreign_unclassified_reference_rejected_without_replacing(self):
        before = self.service.save_calculation(self.users[0], self.calculation())
        with self.assertRaises(ValueError):
            self.service.save_calculation(self.users[0], self.calculation(),
                                          unclassified_stock_ids=(self.foreign,))
        self.assertEqual(self.service.get_saved(self.users[0], 3), before)

    def test_deleted_unclassified_reference_disappears_and_name_is_current(self):
        result = self.calculation()
        saved = self.service.save_calculation(self.users[0], result, unclassified_stock_ids=(self.unclassified,))
        with Session(self.engine) as db:
            db.get(StockItem, int(self.unclassified)).name = "変更後"
            db.commit()
        self.assertEqual(self.service.get_saved(self.users[0], 3).unclassified_stocks[0].stock_name, "変更後")
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.id == int(self.unclassified)))
            db.commit()
        self.assertEqual(self.service.get_saved(self.users[0], 3).unclassified_stocks, ())
        self.assertEqual(self.service.get_saved(self.users[0], 3).id, saved.id)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class ShoppingListsHTTPDatabaseTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.ShoppingListStorageDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.ShoppingListStorageDatabaseTests.tearDownClass.__func__)
    stock = fixtures.ShoppingListStorageDatabaseTests.stock
    cleanup_households = fixtures.ShoppingListStorageDatabaseTests.cleanup_households
    calculation = fixtures.ShoppingListStorageDatabaseTests.calculation
    def setUp(self):
        fixtures.ShoppingListStorageDatabaseTests.setUp(self)
        with mock.patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"],
                                         "REDIS_URL": "redis://unused:6379/0"}):
            self.main = importlib.import_module("main")
        from routers.shopping_lists import get_shopping_list_service
        override = mock.patch.dict(self.main.app.dependency_overrides,
                                   {get_shopping_list_service: lambda: self.service})
        override.start()
        self.addCleanup(override.stop)
        patch = mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": token})
        patch.start()
        self.addCleanup(patch.stop)
        self.client = TestClient(self.main.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        self.headers = {"Authorization": "Bearer " + self.users[0].uid}

    def get(self, **kwargs):
        return self.client.get("/v1/shopping-lists", headers=self.headers, **kwargs)

    def post(self, days=3):
        return self.client.post("/v1/shopping-lists", headers=self.headers, json={"days": days})

    def test_public_not_created_post_get_and_household_day_isolation(self):
        missing = self.get()
        self.assertEqual(missing.status_code, 200, missing.text)
        self.assertEqual(missing.json()["status"], "not_created")
        self.assertEqual(missing.json()["items"], [])
        self.assertIsNone(missing.json()["shopping_list_id"])
        response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["member_count"], 3)
        self.assertEqual(result["total_portion"], 1.8)
        self.assertEqual(result["unclassified_stocks"],
                         [{"stock_id": self.unclassified, "stock_name": "テスト専用食品"}])
        self.assertEqual(self.get().json(), result)
        self.assertEqual(self.get(params={"days": 7}).json()["status"], "not_created")
        peer = self.client.get("/v1/shopping-lists", headers={"Authorization": "Bearer " + self.users[1].uid})
        self.assertEqual(peer.json()["status"], "not_created")

    def test_expired_free_can_read_saved_but_not_recalculate(self):
        result = self.post().json()
        with Session(self.engine) as db:
            house = db.get(Household, self.households[0])
            house.trial_started_at = datetime.now(UTC) - timedelta(days=30)
            db.commit()
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["can_recalculate"])
        self.assertEqual(response.json()["calculated_at"], result["calculated_at"])
        denied = self.post()
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json(), {"error": {
            "code": "PAID_FEATURE_REQUIRED",
            "message": "この機能は、お試し期間中か、有料プランで使えます", "details": [],
        }})
        self.assertEqual(self.get().json()["items"], result["items"])

    def test_paid_trial_expiration_and_missing_paid_deadline(self):
        now = datetime.now(UTC)
        for plan, start, end, allowed in (
            ("free", now, None, True), ("free", now-timedelta(days=15), None, False),
            ("light", now-timedelta(days=30), now+timedelta(days=1), True),
            ("light", now-timedelta(days=30), now-timedelta(seconds=1), False),
            ("light", now-timedelta(days=30), None, False),
        ):
            with Session(self.engine) as db:
                house = db.get(Household, self.households[0])
                house.plan_code, house.trial_started_at, house.current_period_end = plan, start, end
                db.commit()
            response = self.post()
            self.assertEqual(response.status_code, 200 if allowed else 403, response.text)

    def test_get_saved_never_recalculates_or_requires_current_family(self):
        saved = self.post().json()
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.household_id == self.households[0]))
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0]))
            db.commit()
        with mock.patch.object(self.service, "_load_inputs", side_effect=AssertionError("GET recalculated")):
            response = self.get()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["items"], saved["items"])
        self.assertEqual(response.json()["member_count"], saved["member_count"])
        self.assertEqual(response.json()["unclassified_stocks"], [])

    def test_invalid_days_and_forged_household_are_422(self):
        for days in (None, True, "3", 3.0, 0, 4, 8):
            response = self.post(days)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["details"][0]["field"], "days")
        for days in ("abc", "3.0", "4", ""):
            self.assertEqual(self.get(params={"days": days}).status_code, 422)
        self.assertEqual(self.client.post("/v1/shopping-lists", headers=self.headers,
                                         json={"days": 3, "household_id": self.households[1]}).status_code, 422)

    def test_rollback_after_partial_save_keeps_previous_result(self):
        before = self.post().json()
        with mock.patch.object(self.service, "_read_saved", side_effect=RuntimeError("SQL synthetic-private")):
            response = self.post()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("synthetic-private", response.text)
        self.assertEqual(self.get().json(), before)

    def test_concurrent_recalculations_and_reader_never_mix_results(self):
        entered, second_attempted, released = (threading.Event() for _ in range(3))
        original_save = self.service._save_calculation
        original_household = self.service._household
        first_thread = [None]

        def save(*args):
            result = original_save(*args)
            if threading.get_ident() == first_thread[0]:
                entered.set()
                if not released.wait(5):
                    raise AssertionError("Writer not released")
            return result

        def household(*args, **kwargs):
            if threading.get_ident() != first_thread[0]:
                second_attempted.set()
            return original_household(*args, **kwargs)

        def first_request():
            first_thread[0] = threading.get_ident()
            return self.service.recalculate(self.users[0], 3)

        with mock.patch.object(self.service, "_save_calculation", side_effect=save), \
             mock.patch.object(self.service, "_household", side_effect=household), ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(first_request)
            try:
                self.assertTrue(entered.wait(5))
                second = pool.submit(self.service.recalculate, self.users[0], 3)
                self.assertTrue(second_attempted.wait(5))
                reader = pool.submit(self.service.get_response, self.users[0], 3)
                self.assertFalse(second.done())
            finally:
                released.set()
            one, two, read = first.result(5), second.result(5), reader.result(5)
        self.assertEqual(one.shopping_list_id, two.shopping_list_id)
        self.assertEqual(read.shopping_list_id, one.shopping_list_id)
        self.assertEqual(one.items, two.items)
        self.assertEqual(read.items, one.items)
        self.assertEqual(self.get().json(), two.model_dump(mode="json"))

    def test_null_expiry_zero_count_and_empty_bulk_are_known_zero(self):
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0],
                                              StockItem.id.not_in([int(self.zero), int(self.empty)])))
            db.commit()
        response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()
        self.assertEqual(saved["unclassified_stocks"], [])
        self.assertTrue(all(item["stock_amount"] == 0 and item["stock_unknown_reasons"] == []
                            for item in saved["items"]))
        self.assertEqual(self.get().json(), saved)
        self.assertEqual(self.post().json()["shopping_list_id"], saved["shopping_list_id"])
        with Session(self.engine) as db:
            for stock_id in (self.zero, self.empty):
                stock = db.get(StockItem, int(stock_id))
                self.assertIsNone(stock.expires_on)
                self.assertEqual((stock.quantity, stock.remaining_level),
                                 (0, None) if stock_id == self.zero else (None, "empty"))

    def test_null_expiry_unclassified_zero_is_returned_separately(self):
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0],
                                              StockItem.id != int(self.zero)))
            db.get(StockItem, int(self.zero)).subcategory_id = None
            db.commit()
        response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["unclassified_stocks"],
                         [{"stock_id": self.zero, "stock_name": "テスト専用食品"}])
        self.assertTrue(all(item["stock_amount"] == 0 for item in response.json()["items"]))

    def test_empty_inventory_known_zero_and_family_missing_post_409(self):
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0]))
            db.commit()
        response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(all(item["stock_amount"] == 0 and item["stock_unknown_reasons"] == []
                            for item in response.json()["items"]))
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.household_id == self.households[0]))
            db.commit()
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "FAMILY_NOT_CONFIGURED")

    def test_public_references_to_foreign_household_are_not_exposed(self):
        from models import ShoppingListUnclassifiedStock
        saved = self.post().json()
        with Session(self.engine) as db:
            db.add(ShoppingListUnclassifiedStock(shopping_list_id=int(saved["shopping_list_id"]),
                                                 stock_item_id=int(self.foreign)))
            db.commit()
        response = self.get()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn(self.foreign, response.text)

    def test_database_errors_and_session_close_are_safe_500(self):
        from sqlalchemy.exc import OperationalError
        error = OperationalError("SQL synthetic-sql", {"private": "synthetic-private"}, Exception("synthetic-original"))
        with mock.patch.object(self.service, "_session", side_effect=error):
            response = self.get()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("synthetic", response.text)
        factory = self.factory

        class ClosingSession:
            def __enter__(self):
                self.db = factory()
                return self.db

            def __exit__(self, *args):
                self.db.close()
                raise error

        with mock.patch.object(self.service, "_session", side_effect=ClosingSession):
            response = self.get()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("synthetic", response.text)

    def test_no_ai_or_usage_queries_and_jst_expiry_day_is_included(self):
        from sqlalchemy import event
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0]))
            water = db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
            self.stock(db, self.households[0], water, expires_on=date(2026, 12, 4),
                       content_amount=Decimal("900"), content_unit="ml")
            self.stock(db, self.households[0], water, expires_on=date(2026, 12, 5),
                       content_amount=Decimal("100"), content_unit="ml")
            db.commit()
        statements = []
        def capture(_connection, _cursor, statement, *_args):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            with mock.patch("services.shopping_list_storage.datetime", wraps=datetime) as clock:
                clock.now.return_value = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
                response = self.post()
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertEqual(response.status_code, 200, response.text)
        water = next(item for item in response.json()["items"] if item["stockpile_group_code"] == "water")
        self.assertEqual(water["stock_amount"], 100)
        self.assertFalse(any("recipe_suggestions" in sql or "photo_scans" in sql for sql in statements))

    def test_uncreated_empty_family_is_409_for_both_days_and_free_trial(self):
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.household_id == self.households[0]))
            db.commit()
        for expired in (False, True):
            if expired:
                with Session(self.engine) as db:
                    db.get(Household, self.households[0]).trial_started_at = datetime.now(UTC) - timedelta(days=30)
                    db.commit()
            for days in (3, 7):
                response = self.get(params={"days": days})
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json()["error"]["code"], "FAMILY_NOT_CONFIGURED")
                self.assertIsNone(self.service.get_saved(self.users[0], days))
        peer = self.client.get("/v1/shopping-lists", headers={"Authorization": "Bearer " + self.users[1].uid})
        self.assertEqual(peer.status_code, 200, peer.text)
        self.assertEqual(peer.json()["status"], "not_created")

    def test_above_js_safe_integer_is_not_rounded_or_committed(self):
        from dataclasses import replace
        from services.shopping_list_calculations import ShoppingListCalculationService
        before = self.post().json()
        result = self.calculation()
        def large_amount(value):
            return replace(result, items=tuple(replace(item, stock_amount=value, shortage_amount=0)
                                              if item.stockpile_group_code == "water" else item
                                              for item in result.items))
        safe = large_amount(9007199254740991)
        with mock.patch.object(ShoppingListCalculationService, "calculate", return_value=safe):
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(next(item for item in response.json()["items"] if item["stockpile_group_code"] == "water")
                         ["stock_amount"], 9007199254740991)
        before = response.json()
        with mock.patch.object(ShoppingListCalculationService, "calculate", return_value=large_amount(9007199254740992)):
            response = self.post()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.get().json(), before)

    def test_sufficient_stocks_and_all_reasons_clear_on_recalculation(self):
        self.assertTrue(any(item["stock_amount"] is None for item in self.post().json()["items"]))
        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0]))
            for code, amount in (("drinking_water", Decimal("999999.99")), ("dried_noodles", None),
                                 ("eggs", None), ("frozen_vegetables", None), ("snacks", None)):
                minor = db.scalar(select(Subcategory).where(Subcategory.code == code))
                if minor is None:
                    raise AssertionError("Expected master fixture is absent")
                self.stock(db, self.households[0], minor, quantity=999, content_amount=amount,
                           content_unit="ml" if amount else None)
            db.commit()
        response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["unclassified_stocks"], [])
        self.assertTrue(all(item["shortage_amount"] == 0 and item["stock_unknown_reasons"] == []
                            for item in response.json()["items"]))
        self.assertEqual(self.get().json(), response.json())

    def test_uninitialized_uid_does_not_create_account(self):
        for method in ("GET", "POST"):
            response = self.client.request(method, "/v1/shopping-lists", headers={"Authorization": "Bearer absent-synthetic"},
                                           json={"days": 3} if method == "POST" else None)
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")

    def test_free_saved_result_survives_family_removal_and_other_days_return_409(self):
        before = self.post().json()
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.household_id == self.households[0]))
            db.get(Household, self.households[0]).trial_started_at = datetime.now(UTC) - timedelta(days=30)
            db.commit()
        response = self.get()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["items"], before["items"])
        self.assertEqual(response.json()["member_count"], before["member_count"])
        self.assertEqual(response.json()["calculated_at"], before["calculated_at"])
        self.assertFalse(response.json()["can_recalculate"])
        other_days = self.get(params={"days": 7})
        self.assertEqual(other_days.status_code, 409)
        self.assertEqual(other_days.json()["error"]["code"], "FAMILY_NOT_CONFIGURED")

    def test_legacy_unsafe_saved_amount_is_not_exposed_or_rewritten(self):
        from dataclasses import replace
        result = self.calculation()
        huge = 9007199254740992
        result = replace(result, items=tuple(replace(item, stock_amount=huge, shortage_amount=0)
                                             if item.stockpile_group_code == "water" else item for item in result.items))
        saved = self.service.save_calculation(self.users[0], result)
        response = self.get()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
        self.assertNotIn(str(huge), response.text)
        with Session(self.engine) as db:
            item = db.get(ShoppingListItem, (int(saved.id), "water"))
            self.assertEqual(item.stock_amount, huge)
        peer = self.client.get("/v1/shopping-lists", headers={"Authorization": "Bearer " + self.users[1].uid})
        self.assertEqual(peer.status_code, 200)
        self.assertEqual(peer.json()["status"], "not_created")


    def test_cook_and_recalculate_do_not_deadlock_on_household_foreign_key(self):
        """Both services lock the household before stock rows (#138).

        Pause cooking after its household lock and verify PostgreSQL reports
        shopping blocked by it. Do not force the obsolete stock-first order:
        shopping cannot reach stock while cooking holds the household lock.
        Real services use independent Sessions; an observer confirms contention.
        """
        from time import monotonic, sleep
        from uuid import uuid4

        from sqlalchemy import event, func, text

        from models import CookLog, MealPlan, MealPlanItem, MealPlanStockUse, Recipe
        from schemas.cook_completion import CookCompleteRequest
        from services.cook_completion_service import CookCompletionService

        with Session(self.engine) as db:
            db.execute(delete(StockItem).where(StockItem.household_id == self.households[0]))
            water = db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
            stock_id = int(self.stock(db, self.households[0], water, quantity=3,
                                      content_amount=Decimal("100"), content_unit="ml"))
            recipe = Recipe(code="shopping_cook_" + uuid4().hex, name="同時実行テスト専用",
                            servings=2, cook_minutes=0, steps=["開ける"], cooking_method="非加熱",
                            uses_fire=False, uses_cooking_water=False, cooking_water_ml=0,
                            has_staple=True, has_protein=False, has_vegetable=False)
            db.add(recipe)
            db.flush()
            recipe_id = recipe.id
            db.commit()

        def cleanup_recipe():
            # Only this test's synthetic households/recipe. FK dependents first.
            self.cleanup_households()
            with Session(self.engine) as db:
                db.execute(delete(Recipe).where(Recipe.id == recipe_id))
                db.commit()
        self.addCleanup(cleanup_recipe)

        saved_id = None
        # First creation and replacement both use the same public service path.
        for initial_quantity in (3, 2):
            with self.subTest(initial_quantity=initial_quantity):
                with Session(self.engine) as db:
                    stock = db.get(StockItem, stock_id)
                    initial_version = stock.version
                    plan = MealPlan(household_id=self.households[0], kind="today", mode="normal",
                                    status="success", items=[MealPlanItem(recipe_id=recipe_id, rank=1,
                                                                         servings=Decimal("1.8"))])
                    db.add(plan)
                    db.flush()
                    item_id = plan.items[0].id
                    db.add(MealPlanStockUse(meal_plan_item_id=item_id, stock_item_id=stock_id,
                        stock_version=initial_version, quantity=1, calculation_status="verified",
                        stock_name=stock.name, expires_on=stock.expires_on,
                        expiry_precision=stock.expiry_precision, unit_id=stock.unit_id))
                    db.commit()
                request = CookCompleteRequest(suggestion_id=str(item_id), idempotency_key=uuid4().hex,
                    expected_stock_versions=[{"stock_id": str(stock_id), "version": initial_version}])
                cook_locked, shopping_attempted, release_cook = (
                    threading.Event(), threading.Event(), threading.Event()
                )
                threads, pids, errors = {}, {}, []

                def timeout(connection):
                    connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")

                def before_sql(connection, _cursor, statement, *_args):
                    if (threading.get_ident() == threads.get("shopping")
                            and "FROM households" in statement and "FOR" in statement):
                        self.assertIn("FOR NO KEY UPDATE", statement)
                        pids["shopping"] = connection.connection.driver_connection.info.backend_pid
                        shopping_attempted.set()

                def after_sql(connection, _cursor, statement, *_args):
                    if (threading.get_ident() == threads.get("cook")
                            and "FROM households" in statement and "FOR UPDATE" in statement):
                        pids["cook"] = connection.connection.driver_connection.info.backend_pid
                        cook_locked.set()
                        if not release_cook.wait(5):
                            raise AssertionError("Household contention was not observed in time")

                def db_error(context):
                    # Preserve only SQLSTATE, never SQL/parameters/exception text.
                    errors.append(getattr(context.original_exception, "sqlstate", None))

                def cook():
                    threads["cook"] = threading.get_ident()
                    try:
                        with Session(self.engine) as db:
                            return CookCompletionService(db).complete(self.households[0], recipe_id, request)
                    except Exception as error:
                        return type(error).__name__

                def shopping():
                    threads["shopping"] = threading.get_ident()
                    try:
                        return self.service.recalculate(self.users[0], 3)
                    except Exception as error:
                        return type(error).__name__

                listeners = [("begin", timeout), ("before_cursor_execute", before_sql),
                             ("after_cursor_execute", after_sql), ("handle_error", db_error)]
                for name, callback in listeners:
                    event.listen(self.engine, name, callback)
                try:
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        cooking = pool.submit(cook)
                        try:
                            self.assertTrue(cook_locked.wait(5))
                            calculating = pool.submit(shopping)
                            self.assertTrue(shopping_attempted.wait(5))
                            blocked = False
                            with self.engine.connect() as observer:
                                until = monotonic() + 4
                                while monotonic() < until:
                                    blocked = observer.scalar(text(
                                        "SELECT :cook = ANY(pg_blocking_pids(:shopping))"
                                    ), pids)
                                    if blocked:
                                        break
                                    sleep(0.01)
                            self.assertTrue(blocked, "Shopping must actually wait for cooking's household lock")
                        finally:
                            release_cook.set()
                        cooked, saved = cooking.result(10), calculating.result(10)
                    self.assertEqual(errors, [], "Concurrent services must not deadlock (40P01)")
                    self.assertEqual(cooked.status, "completed")
                    self.assertEqual(saved.status, "saved")
                finally:
                    release_cook.set()
                    for name, callback in listeners:
                        event.remove(self.engine, name, callback)
                if saved_id is not None:
                    self.assertEqual(saved.shopping_list_id, saved_id)
                saved_id = saved.shopping_list_id
                water = next(item for item in saved.items if item.stockpile_group_code == "water")
                self.assertEqual(water.stock_amount, (initial_quantity - 1) * 100)
                self.assertEqual(self.get().json(), saved.model_dump(mode="json"))
                with Session(self.engine) as db:
                    replay = CookCompletionService(db).complete(self.households[0], recipe_id, request)
                    self.assertEqual(replay, cooked)
                    stock = db.get(StockItem, stock_id)
                    self.assertEqual((stock.quantity, stock.version), (initial_quantity - 1, initial_version + 1))
                    self.assertEqual(db.scalar(select(func.count()).select_from(CookLog).where(
                        CookLog.household_id == self.households[0])), 4 - initial_quantity)
                    self.assertEqual(db.get(StockItem, int(self.foreign)).quantity, 99)
                peer = self.client.get("/v1/shopping-lists", headers={"Authorization": "Bearer " + self.users[1].uid})
                self.assertEqual(peer.status_code, 200)
                self.assertEqual(peer.json()["status"], "not_created")
