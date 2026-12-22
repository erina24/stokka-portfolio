"""Dedicated PostgreSQL only; test data is rolled back or explicitly cleaned up.

Optional TEST_MASTRA_URL runs real internal HTTP -> Mastra Agents -> DB callback
with a mock model. Never start/migrate the developer database or use a real key.
"""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
import importlib
import json
import os
from pathlib import Path
import threading
import time
import unittest
from zoneinfo import ZoneInfo
from unittest import mock

from sqlalchemy import create_engine, delete, event, null, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.auth import CurrentUser
from core.meal_context import ContextError, issue_context, verify_context
from core.meal_deadline import MealDeadline, MealWorkCancelled, guard_meal_sql
from models import (FamilyMember, Household, Recipe, RecipeIngredient, StockItem, Subcategory, Unit, User)
from services.meal_agent_scope import prepare_input, registry, scoped_search
from tests.cache_test_support import isolate_recipe_search_cache


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires disposable TEST_DATABASE_URL")
class MealAgentDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config
        cls.engine = create_engine(make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql+psycopg"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]}):
            command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        isolate_recipe_search_cache(self)
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.households = [Household(), Household()]
        self.db.add_all(self.households)
        self.db.flush()
        self.uid = "private-user-uid-" + str(self.households[0].id)
        self.users = [User(firebase_uid=self.uid + str(index), household_id=h.id) for index, h in enumerate(self.households)]
        self.db.add_all(self.users)
        self.member = FamilyMember(household_id=self.households[0].id, age_group="adult", nickname="private-N")
        self.db.add(self.member)
        self.db.flush()
        self.minors = list(self.db.scalars(select(Subcategory).order_by(Subcategory.id).limit(2)))
        if len(self.minors) != 2:
            raise AssertionError("Expected migration masters")
        self.codes = [minor.code for minor in self.minors]
        self.unit = self.db.scalar(select(Unit).where(Unit.code == "bag"))
        self.stock = []
        self.recipes = []
        for index, (h, minor) in enumerate(zip(self.households, self.minors)):
            stock = StockItem(household_id=h.id, name="private-stock-name", category_id=minor.category_id,
                              subcategory_id=minor.id, quantity_type="count", quantity=3, unit_id=self.unit.id,
                              expires_on=datetime.now(ZoneInfo("Asia/Tokyo")).date() + timedelta(days=30), expiry_precision="day", expiry_type="best_before",
                              content_amount=Decimal("0.01"), content_unit="g")
            recipe = Recipe(code=f"meal-http-test-{h.id}", name=f"Test recipe {index}", servings=1,
                            cook_minutes=1, steps=["test only"], can_be_main_meal=True, cooking_method="非加熱",
                            uses_fire=False, uses_microwave=False, uses_cooking_water=False, cooking_water_ml=0,
                            has_staple=True, has_protein=False, has_vegetable=False)
            self.db.add_all([stock, recipe])
            self.db.flush()
            self.db.add(RecipeIngredient(recipe_id=recipe.id, name="test ingredient", from_stock=True,
                                         category_id=minor.category_id, subcategory_id=minor.id,
                                         amount=Decimal("0.01"), unit_id=self.unit.id))
            self.stock.append(stock)
            self.recipes.append(recipe)
        self.db.flush()
        self.contexts = []
        for user in self.users:
            context = verify_context(issue_context(uid=user.firebase_uid, household_id=user.household_id,
                mode="normal", key="test-signing-key", ttl_seconds=220), key="test-signing-key")
            registry.open(context)
            self.contexts.append(context)
            self.addCleanup(registry.close, context)

    def test_household_scope_and_private_fields_decimal_and_null(self):
        account, payload = prepare_input(self.db, self.users[0].firebase_uid, kind="today", mode="normal")
        self.assertEqual(account.household_id, self.households[0].id)
        raw = json.dumps(payload)
        for private in (self.uid, "private-N", "private-stock-name", "household_id", "firebase_uid"):
            self.assertNotIn(private, raw)
        self.assertEqual(payload["members"][0]["member_ref"], "m1")
        self.assertEqual(payload["stocks"][0]["content_amount"], "0.01")
        self.assertEqual(payload["stocks"][0]["category_minor_code"], self.minors[0].code)
        for index, context in enumerate(self.contexts):
            result = scoped_search(self.db, context)
            self.assertIn(str(self.recipes[index].id), result.candidate_ids)
            self.assertNotIn(str(self.recipes[1-index].id), result.candidate_ids)
            self.assertEqual(result.recipes[0].ingredients[0].amount, Decimal("0.01"))

    def test_search_uses_authenticated_household_time_limit_for_both_kinds(self):
        first, second = self.recipes
        second.cook_minutes = 20
        # Both households have the same stock classification; only their own
        # Backend-loaded time limit differs, not model-supplied search arguments.
        self.stock[1].subcategory_id = self.minors[0].id
        self.stock[1].category_id = self.minors[0].category_id
        ingredient = self.db.scalar(select(RecipeIngredient).where(RecipeIngredient.recipe_id == second.id))
        ingredient.subcategory_id = self.minors[0].id
        ingredient.category_id = self.minors[0].category_id
        self.households[0].cooking_time_minutes = 10
        self.households[1].cooking_time_minutes = 20
        self.db.flush()
        for kind in ('today', 'three_days'):
            with self.subTest(kind=kind):
                _, payload = prepare_input(self.db, self.users[0].firebase_uid, kind=kind, mode='normal')
                self.assertEqual(payload['cooking_time_minutes'], 10)
                result = scoped_search(self.db, self.contexts[0])
                self.assertEqual(result.candidate_ids, [str(first.id)])
                self.assertTrue(all(r.cook_minutes <= 10 for r in result.recipes))
        self.assertEqual(scoped_search(self.db, self.contexts[1]).candidate_ids, [str(first.id), str(second.id)])

    def test_time_filtered_empty_result_is_successful_search_not_tool_failure(self):
        self.households[0].cooking_time_minutes = 10
        self.recipes[0].cook_minutes = 11
        self.db.flush()
        result = scoped_search(self.db, self.contexts[0])
        self.assertEqual(result.model_dump(), dict(candidate_ids=[], recipes=[], alternative_relations=[]))
        ledger = registry.snapshot(self.contexts[0])
        self.assertEqual(ledger['calls'], 1)
        self.assertFalse(ledger['failed'])
        self.assertEqual(ledger['recipes'], set())

    def test_stock_tags_do_not_change_search_or_enter_model_input(self):
        from models import StockItemTag, StockTag

        before = scoped_search(self.db, self.contexts[0]).model_dump(mode="json")
        tag = StockTag(household_id=self.households[0].id, name="private-stock-tag")
        self.db.add(tag)
        self.db.flush()
        self.db.add(StockItemTag(stock_item_id=self.stock[0].id, tag_id=tag.id))
        self.db.flush()
        after = scoped_search(self.db, self.contexts[0]).model_dump(mode="json")
        self.assertEqual(after, before)
        _, payload = prepare_input(self.db, self.users[0].firebase_uid, kind="today", mode="normal")
        self.assertNotIn("private-stock-tag", json.dumps(payload))

    def test_positive_stock_filter_zero_empty_expired_and_unknown_subcategory(self):
        stock = self.stock[0]
        for changes in ({"quantity": 0}, {"expires_on": datetime.now(ZoneInfo("Asia/Tokyo")).date() - timedelta(days=2)}, {"subcategory_id": None},
                        {"quantity_type": "bulk", "quantity": None, "unit_id": None, "remaining_level": "empty"}):
            with self.subTest(changes=changes):
                old = {key: getattr(stock, key) for key in changes}
                for key, value in changes.items():
                    setattr(stock, key, value)
                self.db.flush()
                self.assertEqual(scoped_search(self.db, self.contexts[0]).candidate_ids, [])
                for key, value in old.items():
                    setattr(stock, key, value)
                self.db.flush()
        stock.expires_on = datetime.now(ZoneInfo("Asia/Tokyo")).date()
        self.db.flush()
        self.assertIn(str(self.recipes[0].id), scoped_search(self.db, self.contexts[0]).candidate_ids)

    def test_account_membership_change_closed_context_and_db_failure_fail_closed(self):
        user = self.users[0]
        user.household_id = self.households[1].id
        self.db.flush()
        with self.assertRaises(ContextError):
            scoped_search(self.db, self.contexts[0])
        user.household_id = self.households[0].id
        self.db.flush()
        registry.close(self.contexts[0])
        with self.assertRaises(ContextError):
            scoped_search(self.db, self.contexts[0])

    def test_modes_and_no_writes_from_search(self):
        self.recipes[0].uses_fire = True
        self.db.flush()
        context = verify_context(issue_context(uid=self.users[0].firebase_uid, household_id=self.households[0].id,
            mode="no_fire", key="test-signing-key", ttl_seconds=220), key="test-signing-key")
        registry.open(context)
        self.addCleanup(registry.close, context)
        before = (self.stock[0].quantity, self.stock[0].version)
        self.assertEqual(scoped_search(self.db, context).candidate_ids, [])
        self.assertEqual((self.stock[0].quantity, self.stock[0].version), before)
        self.stock[0].quantity = 0
        self.stock[0].expires_on = null()
        self.stock[0].expiry_precision = null()
        self.stock[0].expiry_type = null()
        self.db.flush()
        self.assertEqual(scoped_search(self.db, self.contexts[0]).candidate_ids, [])

    def commit_fixtures(self):
        self.db.commit()

        def cleanup():
            with Session(self.engine) as db:
                db.execute(delete(Recipe).where(Recipe.id.in_([r.id for r in self.recipes])))
                db.execute(delete(Household).where(Household.id.in_([h.id for h in self.households])))
                db.commit()

        self.addCleanup(cleanup)

    def test_prepare_timeout_prevents_all_later_sql(self):
        from services.meal_agent import MealAgentService, MealAgentSettings
        self.commit_fixtures()
        entered, release, finished, timed_out = (threading.Event() for _ in range(4))
        later_queries = []

        def before(_conn, _cursor, statement, *_args):
            if timed_out.is_set():
                later_queries.append(statement)

        def after(_conn, _cursor, statement, *_args):
            if "FROM users" in statement and not entered.is_set():
                entered.set()
                release.wait(2)

        @contextmanager
        def factory():
            try:
                with Session(self.engine) as db:
                    yield db
            finally:
                finished.set()

        async def exercise():
            settings = MealAgentSettings("http://unused/service", "test-token", "test-key", 0.05, 1)
            with mock.patch.object(MealAgentSettings, "from_env", return_value=settings):
                try:
                    await MealAgentService(session_factory=factory).generate(
                        CurrentUser(self.users[0].firebase_uid, None), kind="today", mode="normal")
                    self.fail("expected the preparation deadline")
                except TimeoutError:
                    timed_out.set()
                finally:
                    release.set()
                self.assertTrue(await asyncio.to_thread(finished.wait, 2))

        event.listen(self.engine, "before_cursor_execute", before)
        event.listen(self.engine, "after_cursor_execute", after)
        try:
            asyncio.run(exercise())
        finally:
            release.set()
            event.remove(self.engine, "before_cursor_execute", before)
            event.remove(self.engine, "after_cursor_execute", after)
        self.assertTrue(entered.is_set())
        self.assertEqual(later_queries, [], "must not start another SQL after the caller's timeout")

    def test_sql_timeout_is_capped_and_shrinks_with_shared_remaining_budget(self):
        now = [100.0]
        budget = MealDeadline(2, clock=lambda: now[0])
        statement = text("SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'")
        with guard_meal_sql(self.db, budget):
            self.assertEqual(self.db.scalar(statement), 2000)
            now[0] += 0.5
            self.assertEqual(self.db.scalar(statement), 1500)
        with guard_meal_sql(self.db, MealDeadline(30)):
            self.assertEqual(self.db.scalar(statement), 10000)

    def test_cancelled_budget_never_executes_another_application_sql(self):
        budget = MealDeadline(10)
        completed = []

        def after(_conn, _cursor, statement, *_args):
            completed.append(statement)

        event.listen(self.engine, "after_cursor_execute", after)
        try:
            with self.assertRaises(MealWorkCancelled), guard_meal_sql(self.db, budget):
                budget.cancel()
                self.db.execute(text("SELECT 1"))
        finally:
            event.remove(self.engine, "after_cursor_execute", after)
        self.assertEqual(completed, [])

    def test_inflight_sql_is_limited_to_remaining_budget(self):
        with self.assertRaises(TimeoutError), guard_meal_sql(self.db, MealDeadline(0.05)):
            self.db.execute(text("SELECT pg_sleep(0.2)"))

    def test_guard_and_transaction_local_setting_do_not_leak_to_later_requests(self):
        statement = text("SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'")
        with Session(self.engine) as db:
            original = db.scalar(statement)
            db.rollback()
            budget = MealDeadline(1)
            with guard_meal_sql(db, budget):
                self.assertTrue(0 < db.scalar(statement) <= 1000)
            db.rollback()
            budget.cancel()
            # Listener was removed and SET LOCAL rolled back; ordinary APIs are unaffected.
            self.assertEqual(db.scalar(statement), original)

    @unittest.skipUnless(os.getenv("TEST_MASTRA_URL"), "Requires mock-model Mastra HTTP peer")
    def test_real_http_two_stage_agents_to_db_and_back(self):
        import uvicorn
        from services.meal_agent import MealAgentService
        from routers import internal_recipes
        self.commit_fixtures()
        @contextmanager
        def factory():
            with Session(self.engine) as db:
                yield db
        env = {"MEAL_AGENT_ENABLED": "1", "MASTRA_GENERATE_URL": os.environ["TEST_MASTRA_URL"],
               "MEAL_CONTEXT_SIGNING_KEY": "test-signing-key", "MASTRA_INTERNAL_TOKEN": "test-service-token",
               "DATABASE_URL": os.environ["TEST_DATABASE_URL"], "REDIS_URL": "redis://unused/0"}
        with mock.patch.dict(os.environ, env), mock.patch.object(internal_recipes, "SessionLocal", factory):
            app = importlib.import_module("main").app
            server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=18590, log_level="critical", access_log=False))
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            try:
                limit = time.monotonic() + 10
                while not server.started and time.monotonic() < limit:
                    time.sleep(0.01)
                self.assertTrue(server.started)
                service = MealAgentService(session_factory=factory)
                async def generate_pair():
                    return await asyncio.gather(*(service.generate(CurrentUser(user.firebase_uid, None),
                                                  kind="today", mode="normal") for user in self.users))
                for index, result in enumerate(asyncio.run(generate_pair())):
                    self.assertTrue(result["readyForDomainValidation"])
                    self.assertTrue(result["stage1"]["text"].startswith("```json\n"))
                    self.assertIn(str(self.recipes[index].id), result["search"]["recipeIds"])
                    self.assertNotIn(str(self.recipes[1-index].id), result["search"]["recipeIds"])
                    self.assertEqual(result["formatted"]["selections"][0]["recipe_id"], str(self.recipes[index].id))
            finally:
                server.should_exit = True
                thread.join(timeout=10)
