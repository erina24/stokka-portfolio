"""Dedicated PostgreSQL + Redis tests for the scoped recipe-search cache."""

from datetime import datetime, timedelta
from decimal import Decimal
import os
from pathlib import Path
import threading
import time
import unittest
from unittest import mock
from uuid import uuid4
from zoneinfo import ZoneInfo

import redis
from sqlalchemy import create_engine, delete, event, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.meal_context import issue_context, verify_context
from models import (
    AppSetting,
    FamilyMember,
    Household,
    Recipe,
    RecipeIngredient,
    StockItem,
    Subcategory,
    Unit,
    User,
)
from services.meal_agent_scope import prepare_input, registry, scoped_search
from services.recipe_search_cache import RecipeSearchCache, RecipeSearchCacheQuery
from services.recipe_master_generation import bump_recipe_master_generation

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL")
GENERATION_KEY = "recipe_master_generation"
SIGNING_KEY = "cache-test-signing-key"
BACKEND_DIR = Path(__file__).resolve().parents[1]


@unittest.skipUnless(
    TEST_DATABASE_URL and TEST_REDIS_URL,
    "Requires disposable TEST_DATABASE_URL and TEST_REDIS_URL",
)
class ScopedRecipeSearchCacheDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config

        cls.engine = create_engine(
            make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg"),
            pool_size=5,
            max_overflow=5,
        )
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(Config(str(BACKEND_DIR / "alembic.ini")), "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.households = []
        self.recipes = []
        self.contexts = []
        with Session(self.engine) as db:
            minors = list(db.scalars(select(Subcategory).order_by(Subcategory.id).limit(2)))
            unit = db.scalar(select(Unit).where(Unit.code == "bag"))
            if len(minors) != 2 or unit is None:
                raise AssertionError("Expected migrated recipe-search masters")
            self.minor_ids = [minor.id for minor in minors]
            self.minor_codes = [minor.code for minor in minors]
            self.minor_category_ids = [minor.category_id for minor in minors]
            unit_id = unit.id
            self.users = []
            self.stocks = []
            for index in range(2):
                household = Household()
                db.add(household)
                db.flush()
                user = User(firebase_uid=f"cache-test-{uuid4().hex}", household_id=household.id)
                stock = StockItem(
                    household_id=household.id,
                    name=f"cache-test-stock-{index}",
                    category_id=self.minor_category_ids[index],
                    subcategory_id=self.minor_ids[index],
                    quantity_type="count",
                    quantity=3,
                    unit_id=unit_id,
                    expires_on=datetime.now(ZoneInfo("Asia/Tokyo")).date() + timedelta(days=30),
                    expiry_precision="day",
                    expiry_type="best_before",
                    content_amount=Decimal("0.01"),
                    content_unit="g",
                )
                recipe = Recipe(
                    code=f"CACHE-{uuid4().hex[:12]}",
                    name=f"Cache test recipe {index}",
                    servings=1,
                    cook_minutes=20,
                    steps=["Test only"],
                    can_be_main_meal=True,
                    cooking_method="非加熱",
                    uses_fire=False,
                    uses_microwave=False,
                    uses_cooking_water=False,
                    cooking_water_ml=0,
                    has_staple=True,
                    has_protein=False,
                    has_vegetable=False,
                )
                db.add_all([user, stock, recipe])
                db.flush()
                ingredient = RecipeIngredient(
                    recipe_id=recipe.id,
                    name=f"Cache test ingredient {index}",
                    from_stock=True,
                    category_id=self.minor_category_ids[index],
                    subcategory_id=self.minor_ids[index],
                    amount=Decimal("0.01"),
                    unit_id=unit_id,
                )
                member = FamilyMember(
                    household_id=household.id,
                    age_group="adult",
                    nickname=f"Cache{index}",
                )
                db.add_all([ingredient, member])
                self.households.append(household)
                self.users.append(user)
                self.stocks.append(stock)
                self.recipes.append(recipe)

            setting = db.get(AppSetting, GENERATION_KEY)
            if setting is None:
                setting = AppSetting(key=GENERATION_KEY, value=1, note="Recipe master cache generation")
                db.add(setting)
            else:
                setting.value += 1
            db.flush()
            self.generation = setting.value
            db.commit()
            self.household_ids = [household.id for household in self.households]
            self.recipe_ids = [recipe.id for recipe in self.recipes]
            self.stock_ids = [stock.id for stock in self.stocks]
            self.user_uids = [user.firebase_uid for user in self.users]

        for user in self.users:
            context = verify_context(
                issue_context(
                    uid=user.firebase_uid,
                    household_id=user.household_id,
                    mode="normal",
                    key=SIGNING_KEY,
                    ttl_seconds=220,
                ),
                key=SIGNING_KEY,
            )
            registry.open(context)
            self.contexts.append(context)

        self.redis = redis.Redis.from_url(
            TEST_REDIS_URL,
            decode_responses=False,
            socket_timeout=0.2,
            socket_connect_timeout=0.2,
        )
        self.redis.ping()
        self.cache = RecipeSearchCache(self.redis, namespace=f"test-{uuid4().hex}")
        self.recipe_selects = []

        def count_recipe_queries(_conn, _cursor, statement, *_args):
            normalized = " ".join(statement.lower().split())
            if normalized.startswith("select recipes.id from recipes where recipes.can_be_main_meal"):
                self.recipe_selects.append(statement)

        self.count_recipe_queries = count_recipe_queries
        event.listen(self.engine, "before_cursor_execute", count_recipe_queries)

    def tearDown(self):
        event.remove(self.engine, "before_cursor_execute", self.count_recipe_queries)
        for context in self.contexts:
            registry.close(context)
        self.cache.close()
        with Session(self.engine) as db:
            db.execute(delete(Recipe).where(Recipe.id.in_(self.recipe_ids)))
            db.execute(delete(Household).where(Household.id.in_(self.household_ids)))
            db.commit()

    def _search(self, context):
        with mock.patch(
            "services.meal_agent_scope._recipe_search_cache",
            return_value=self.cache,
        ):
            with Session(self.engine) as db:
                return scoped_search(db, context)

    def _query(self, household_index=0):
        return RecipeSearchCacheQuery(
            household_id=self.household_ids[household_index],
            master_generation=self.generation,
            stock_subcategory_codes=[self.minor_codes[household_index]],
            mode="normal",
            cooking_time_minutes=None,
        )

    def _new_context(self, user_index=0):
        user = self.users[user_index]
        context = verify_context(
            issue_context(
                uid=user.firebase_uid,
                household_id=user.household_id,
                mode="normal",
                key=SIGNING_KEY,
                ttl_seconds=220,
            ),
            key=SIGNING_KEY,
        )
        registry.open(context)
        self.contexts.append(context)
        return context

    def test_real_cache_hit_ttl_time_condition_and_fresh_stock_and_family(self):
        context = self.contexts[0]
        first = self._search(context)
        after_miss = len(self.recipe_selects)
        self.assertIn(str(self.recipe_ids[0]), first.candidate_ids)
        self.assertGreater(after_miss, 0)
        ttl_ms = self.cache.client.pttl(self._query().key(self.cache.namespace))
        self.assertGreaterEqual(ttl_ms, 299_000)
        self.assertLessEqual(ttl_ms, 300_000)

        second = self._search(context)
        self.assertEqual(second.model_dump(), first.model_dump())
        self.assertEqual(len(self.recipe_selects), after_miss)
        self.assertEqual(registry.snapshot(context)["calls"], 2)

        cache_key = self._query().key(self.cache.namespace)
        self.assertTrue(self.cache.client.pexpire(cache_key, 1))
        time.sleep(0.02)
        self._search(context)
        self.assertGreater(len(self.recipe_selects), after_miss)

        with Session(self.engine) as db:
            db.execute(
                update(Household)
                .where(Household.id == self.household_ids[0])
                .values(cooking_time_minutes=10)
            )
            db.commit()
        before_time_filter = len(self.recipe_selects)
        empty = self._search(context)
        self.assertEqual(empty.candidate_ids, [])
        self.assertGreater(len(self.recipe_selects), before_time_filter)
        after_empty_miss = len(self.recipe_selects)
        self.assertEqual(self._search(context).candidate_ids, [])
        self.assertEqual(len(self.recipe_selects), after_empty_miss)
        self.assertEqual(registry.snapshot(context)["calls"], 5)
        self.assertFalse(registry.snapshot(context)["failed"])

        with Session(self.engine) as db:
            db.execute(update(StockItem).where(StockItem.id == self.stock_ids[0]).values(quantity=0))
            db.add(
                FamilyMember(
                    household_id=self.household_ids[0],
                    age_group="elementary",
                    nickname="Fresh",
                )
            )
            db.commit()
        before_stock_change = len(self.recipe_selects)
        self.assertEqual(self._search(context).candidate_ids, [])
        self.assertGreater(len(self.recipe_selects), before_stock_change)
        with Session(self.engine) as db:
            _, payload = prepare_input(db, self.user_uids[0], kind="today", mode="normal")
        self.assertEqual(len(payload["members"]), 2)
        self.assertEqual(payload["stocks"], [])

    def test_identical_conditions_do_not_share_cache_between_households(self):
        with Session(self.engine) as db:
            second_ingredient = db.scalar(
                select(RecipeIngredient).where(RecipeIngredient.recipe_id == self.recipe_ids[1])
            )
            second_ingredient.category_id = self.minor_category_ids[0]
            second_ingredient.subcategory_id = self.minor_ids[0]
            second_stock = db.get(StockItem, self.stock_ids[1])
            second_stock.category_id = self.minor_category_ids[0]
            second_stock.subcategory_id = self.minor_ids[0]
            bump_recipe_master_generation(db)
            db.commit()
            self.generation += 1

        first = self._search(self.contexts[0])
        after_first = len(self.recipe_selects)
        second = self._search(self.contexts[1])
        self.assertEqual(first.candidate_ids, second.candidate_ids)
        self.assertGreater(len(self.recipe_selects), after_first)
        self.assertEqual(registry.snapshot(self.contexts[0])["calls"], 1)
        self.assertEqual(registry.snapshot(self.contexts[1])["calls"], 1)

    def test_missing_and_invalid_generation_bypass_redis(self):
        with Session(self.engine) as db:
            db.execute(delete(AppSetting).where(AppSetting.key == GENERATION_KEY))
            db.commit()

        with mock.patch.object(self.cache, "get_or_load", wraps=self.cache.get_or_load) as cache_call:
            result = self._search(self.contexts[0])
            self.assertIn(str(self.recipe_ids[0]), result.candidate_ids)
            cache_call.assert_not_called()

        with Session(self.engine) as db:
            db.add(AppSetting(key=GENERATION_KEY, value=0, note="Invalid test generation"))
            db.commit()

        with mock.patch.object(self.cache, "get_or_load", wraps=self.cache.get_or_load) as cache_call:
            result = self._search(self.contexts[0])
            self.assertIn(str(self.recipe_ids[0]), result.candidate_ids)
            cache_call.assert_not_called()

        with Session(self.engine) as db:
            db.execute(
                update(AppSetting)
                .where(AppSetting.key == GENERATION_KEY)
                .values(value=self.generation + 1)
            )
            db.commit()
        self.generation += 1

    def test_corrupt_and_unavailable_redis_fall_back_to_database(self):
        query = self._query()
        key = query.key(self.cache.namespace)
        self.cache.client.set(key, b'{"bad":', ex=300)
        first = self._search(self.contexts[0])
        after_corrupt = len(self.recipe_selects)
        self.assertIn(str(self.recipe_ids[0]), first.candidate_ids)
        self.assertGreater(after_corrupt, 0)
        self.assertTrue(self.cache.client.get(key).startswith(b'{"key":'))

        dead_client = redis.Redis(
            host="127.0.0.1",
            port=1,
            socket_timeout=0.05,
            socket_connect_timeout=0.05,
        )
        dead_cache = RecipeSearchCache(dead_client, namespace=f"dead-{uuid4().hex}")
        try:
            with mock.patch(
                "services.meal_agent_scope._recipe_search_cache",
                return_value=dead_cache,
            ):
                with Session(self.engine) as db:
                    result = scoped_search(db, self._new_context())
            self.assertIn(str(self.recipe_ids[0]), result.candidate_ids)
        finally:
            dead_cache.close()

    def test_zero_is_cached_but_database_failure_is_not_a_success(self):
        with Session(self.engine) as db:
            ingredient = db.scalar(
                select(RecipeIngredient).where(RecipeIngredient.recipe_id == self.recipe_ids[0])
            )
            ingredient.subcategory_id = self.minor_ids[1]
            ingredient.category_id = self.minor_category_ids[1]
            bump_recipe_master_generation(db)
            db.commit()
            self.generation += 1

        context = self._new_context()
        first_empty = self._search(context)
        after_miss = len(self.recipe_selects)
        self.assertEqual(first_empty.candidate_ids, [])
        self.assertEqual(self._search(context).candidate_ids, [])
        self.assertEqual(len(self.recipe_selects), after_miss)
        self.assertEqual(registry.snapshot(context)["calls"], 2)
        self.assertFalse(registry.snapshot(context)["failed"])

        failure_context = self._new_context(user_index=1)
        with mock.patch(
            "services.meal_agent_scope.RecipeSearchService.search",
            side_effect=RuntimeError("test database search failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "test database search failure"):
                self._search(failure_context)
        self.assertTrue(registry.snapshot(failure_context)["failed"])
        self.assertEqual(registry.snapshot(failure_context)["calls"], 0)

    def test_generation_update_waits_for_inflight_search_and_rollback_preserves_cache(self):
        context = self.contexts[0]
        original_result = self._search(context)
        original_name = original_result.recipes[0].name
        old_key = self._query().key(self.cache.namespace)
        self.assertTrue(self.cache.client.exists(old_key))
        self.assertEqual(self.cache.client.delete(old_key), 1)
        self.assertFalse(self.cache.client.exists(old_key))
        selects_before_miss = len(self.recipe_selects)
        entered_cache = threading.Event()
        release_search = threading.Event()
        update_started = threading.Event()
        update_finished = threading.Event()
        search_finished = threading.Event()
        search_result = {}
        errors = []
        original_get_or_load = self.cache.get_or_load

        def pause_before_cache_read(query, loader, *, deadline):
            entered_cache.set()
            if not release_search.wait(5):
                raise TimeoutError("test did not release paused cache lookup")
            return original_get_or_load(query, loader, deadline=deadline)

        def search_worker():
            try:
                search_result["value"] = self._search(context)
            except Exception as exc:
                errors.append(exc)
            finally:
                search_finished.set()

        def update_worker():
            try:
                with Session(self.engine) as db:
                    db.execute(
                        update(Recipe)
                        .where(Recipe.id == self.recipe_ids[0])
                        .values(name="Updated recipe after seed")
                    )
                    update_started.set()
                    bump_recipe_master_generation(db)
                    db.commit()
            except Exception as exc:
                errors.append(exc)
            finally:
                update_finished.set()

        with mock.patch(
            "services.meal_agent_scope._recipe_search_cache",
            return_value=self.cache,
        ), mock.patch.object(self.cache, "get_or_load", side_effect=pause_before_cache_read):
            search_thread = threading.Thread(target=search_worker)
            search_thread.start()
            update_thread = None
            try:
                self.assertTrue(entered_cache.wait(5), "search did not reach the cache")
                update_thread = threading.Thread(target=update_worker)
                update_thread.start()
                self.assertTrue(update_started.wait(5), "seed update did not reach generation increment")
                self.assertFalse(update_finished.wait(0.15), "seed update must wait for the shared generation lock")
            finally:
                release_search.set()
                search_thread.join(5)
                if update_thread is not None:
                    update_thread.join(5)

        self.assertTrue(search_finished.is_set())
        self.assertTrue(update_finished.is_set())
        self.assertFalse(errors, errors)
        self.assertEqual(search_result["value"].recipes[0].name, original_name)
        self.assertGreater(len(self.recipe_selects), selects_before_miss)
        self.assertTrue(self.cache.client.exists(old_key))
        self.generation += 1

        with Session(self.engine) as db:
            setting = db.get(AppSetting, GENERATION_KEY)
            self.assertEqual(setting.value, self.generation)
            self.assertEqual(db.get(Recipe, self.recipe_ids[0]).name, "Updated recipe after seed")

        updated_context = self._new_context()
        updated_result = self._search(updated_context)
        self.assertEqual(updated_result.recipes[0].name, "Updated recipe after seed")
        new_key = self._query().key(self.cache.namespace)
        self.assertTrue(self.cache.client.exists(new_key))
        after_updated_cache = len(self.recipe_selects)

        with Session(self.engine) as db:
            db.execute(
                update(Recipe)
                .where(Recipe.id == self.recipe_ids[0])
                .values(name="Must roll back")
            )
            bump_recipe_master_generation(db)
            db.rollback()

        with Session(self.engine) as db:
            self.assertEqual(db.get(AppSetting, GENERATION_KEY).value, self.generation)
            self.assertEqual(db.get(Recipe, self.recipe_ids[0]).name, "Updated recipe after seed")

        rollback_context = self._new_context()
        rollback_result = self._search(rollback_context)
        self.assertEqual(rollback_result.recipes[0].name, "Updated recipe after seed")
        self.assertEqual(
            len(self.recipe_selects),
            after_updated_cache,
            self.recipe_selects[after_updated_cache:],
        )
        self.assertTrue(self.cache.client.exists(old_key))
        self.assertTrue(self.cache.client.exists(new_key))


if __name__ == "__main__":
    unittest.main()
