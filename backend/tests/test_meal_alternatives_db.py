"""Dedicated PostgreSQL; real search, quota, validation and atomic storage.

Only Agent output is synthetic. No AI call, shared quota bypass or dev DB access.
"""

from copy import deepcopy
from decimal import Decimal
import os
import unittest
from unittest import mock
from uuid import uuid4

from sqlalchemy import delete
from sqlalchemy.orm import Session

from core.auth import CurrentUser
from core.errors import ApiException
from core.meal_context import issue_context, verify_context
from models import FamilyMember, Household, MemberDislike, StockItem
from services import usage_service
from services.account_repository import SqlAccountRepository
from services.mastra_client import MastraHttpClient
from services.meal_agent_scope import registry, scoped_search
from services.meal_proposal_storage import MealProposalStore
from services.meal_suggestions_service import MealSuggestionsService
from services.recipe_search_service import RecipeSearchService
from tests import test_meal_suggestions_db as fixtures
from tests.test_meal_agent import ENV, output


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable TEST_DATABASE_URL')
class MealAlternativeDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.TodayPublicDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.TodayPublicDatabaseTests.asyncTearDown
    selection = fixtures.TodayPublicDatabaseTests.selection
    stock_for = fixtures.TodayPublicDatabaseTests.stock_for
    water_stock = fixtures.TodayPublicDatabaseTests.water_stock

    async def asyncSetUp(self):
        await fixtures.TodayPublicDatabaseTests.asyncSetUp(self)
        self.public_service = MealSuggestionsService(integration=self.service)
        self.child = FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=2)
        self.infant = FamilyMember(household_id=self.household_id, age_group='infant', sort_order=3)
        self.db.add_all([self.child, self.infant])
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=self.child.id, kind='flavor', name='カレー', tag_code='curry'))
        self.db.commit()
        self.stocks = self.stock_for('R003', 'R013', 'R019')
        self.water_stock()
        self.searches = []

    def quota(self):
        with Session(self.engine) as db:
            return usage_service.get_quota(db, self.household_id, 'recipe')

    def latest(self, kind):
        with Session(self.engine) as db:
            return MealProposalStore(db, self.household_id).get_latest(kind=kind, mode='normal')

    async def public(self, kind, choose):
        async def respond(client, payload, *, headers, deadline):
            self.assertGreater(self.quota().reserved, 0)
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                found = scoped_search(db, context)
            self.searches.append(found)
            selections = choose(found)
            if kind == 'three_days':
                selections = [{**item, 'day': 1, 'meal': 'breakfast'} for item in selections]
            return output(selections)
        with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
            if kind == 'today':
                return await self.public_service.generate(self.user)
            return await self.public_service.generate_plan(self.user, mode='normal')

    async def test_valid_alternative_and_partial_are_saved_and_counted_once_for_both_kinds(self):
        for kind in ('today', 'three_days'):
            with self.subTest(kind=kind):
                used = self.quota().used
                def choose(found):
                    self.assertIn(str(self.recipe_ids['R003']), found.candidate_ids)
                    return [self.selection('R003', alternatives=[{'recipe_id': str(self.recipe_ids['R013'])}])]
                response = await self.public(kind, choose)
                self.assertEqual(response.status, 'success' if kind == 'today' else 'partial')
                saved = self.latest(kind)
                self.assertEqual(saved.items[0].alternatives[0].member_ids, (str(self.child.id),))
                self.assertEqual(saved.items[0].alternatives[0].servings, Decimal('0.8'))
                self.assertEqual(len(saved.unfilled_slots), 0 if kind == 'today' else 8)
                self.assertEqual((self.quota().used, self.quota().reserved), (used + 1, 0))

    async def test_not_found_saves_empty_result_without_consuming_quota(self):
        from schemas.recipe_search import RecipeSearchCriteria
        with Session(self.engine) as db:
            raw = RecipeSearchService(db).search(RecipeSearchCriteria(
                stock_subcategory_codes=['packaged_rice', 'retort_curry'], cooking_time_minutes=30))
        # Isolate a cached DB result whose only main has no matching alternative.
        # The raw master/AI boundaries are synthetic; filtering/quota/save are real.
        raw.candidate_ids = [str(self.recipe_ids['R003'])]
        for relation in raw.alternative_relations:
            relation.dislike_tag_code = None
        cache = mock.Mock()
        cache.get_or_load.return_value = raw
        def choose(found):
            self.assertEqual(found.model_dump(), {'candidate_ids': [], 'recipes': [], 'alternative_relations': []})
            return []
        for kind in ('today', 'three_days'):
            with self.subTest(kind=kind), mock.patch('services.meal_agent_scope._recipe_search_cache', return_value=cache):
                response = await self.public(kind, choose)
                self.assertEqual(response.status, 'not_found')
                self.assertEqual((self.quota().used, self.quota().reserved), (0, 0))
                self.assertEqual(self.latest(kind).items, ())

    async def test_invalid_missing_or_extra_alternative_is_not_silently_removed_and_keeps_prior_plan(self):
        for kind in ('today', 'three_days'):
            await self.public(kind, lambda _found: [self.selection('R019')])
            old = self.latest(kind).plan_id
            used = self.quota().used
            for refs in (None, ['m1', 'm2'], ['m3']):
                with self.subTest(kind=kind, refs=refs):
                    alternatives = [] if refs is None else [{'recipe_id': str(self.recipe_ids['R013']), 'member_refs': refs}]
                    with self.assertRaises(ApiException) as caught:
                        await self.public(kind, lambda _found: [self.selection('R003', alternatives=alternatives)])
                    self.assertEqual((caught.exception.status_code, caught.exception.code), (502, 'AI_OUTPUT_INVALID'))
                    self.assertEqual(self.latest(kind).plan_id, old)
                    self.assertEqual((self.quota().used, self.quota().reserved), (used, 0))
        for stock in self.stocks:
            with Session(self.engine) as db:
                row = db.get(StockItem, stock.id)
                self.assertEqual((row.quantity, row.version), (9, 1))

    async def test_family_filter_runs_after_cache_hit_and_is_household_scoped(self):
        from schemas.recipe_search import RecipeSearchCriteria
        # Reuse real DB master results, then simulate repeated cache hits on those
        # same immutable masters. Family decisions must never be cached in them.
        criteria = RecipeSearchCriteria(stock_subcategory_codes=['packaged_rice', 'retort_curry'], cooking_time_minutes=30)
        with Session(self.engine) as db:
            raw = RecipeSearchService(db).search(criteria)
        self.assertIn(str(self.recipe_ids['R003']), raw.candidate_ids)
        for relation in raw.alternative_relations:
            if relation.recipe_id == str(self.recipe_ids['R003']):
                relation.dislike_tag_code = None  # A deliberate test-only master inconsistency.
        before = deepcopy(raw)
        other_uid = 'alternative-test-' + uuid4().hex
        with Session(self.engine) as db:
            account, _ = SqlAccountRepository(db).create_if_absent(other_uid, None)
            other_id = account.household_id
            db.get(Household, other_id).cooking_time_minutes = 30
            db.add(FamilyMember(household_id=other_id, age_group='adult', sort_order=1))
            db.commit()
            other_user = CurrentUser(other_uid, None)
        def remove_other():
            with Session(self.engine) as db, db.begin():
                db.execute(delete(Household).where(Household.id == other_id))
        self.addCleanup(remove_other)
        cache = mock.Mock()
        cache.get_or_load.return_value = raw
        for user, household_id, expected in ((self.user, self.household_id, False), (other_user, other_id, True)):
            context = verify_context(issue_context(uid=user.uid, household_id=household_id, mode='normal',
                key=ENV['MEAL_CONTEXT_SIGNING_KEY'], ttl_seconds=220), key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            registry.open(context)
            try:
                with Session(self.engine) as db, mock.patch('services.meal_agent_scope._recipe_search_cache', return_value=cache):
                    found = scoped_search(db, context)
                self.assertEqual(str(self.recipe_ids['R003']) in found.candidate_ids, expected)
                self.assertEqual(raw, before)
                self.assertEqual(cache.get_or_load.call_args.args[0].household_id, household_id)
            finally:
                registry.close(context)

    async def test_relation_tag_change_within_request_marks_ledger_failed(self):
        from tests.test_meal_alternatives import result
        context = verify_context(issue_context(uid=self.user.uid, household_id=self.household_id, mode='normal',
            key=ENV['MEAL_CONTEXT_SIGNING_KEY'], ttl_seconds=220), key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
        registry.open(context)
        try:
            found = result()
            registry.record(context, found)
            found.alternative_relations[0].dislike_tag_code = None
            with self.assertRaises(ValueError):
                registry.record(context, found)
            self.assertTrue(registry.snapshot(context)['failed'])
        finally:
            registry.close(context)
