"""Real HTTP/DB/quota/cooking; only Firebase and Agent provider are synthetic."""
from copy import deepcopy
from decimal import Decimal
import os
import unittest
from unittest import mock

from sqlalchemy import null, select
from sqlalchemy.orm import Session

from core.meal_context import verify_context
from models import (FamilyMember, MealPlanAlternative, MealPlanAlternativeMember, MealPlanItem,
                    MemberDislike, RecipeAlternative, StockItem, Subcategory)
from services import usage_service
from services.mastra_client import MastraHttpClient
from services.meal_agent_scope import scoped_search
from services.meal_proposal_storage import MealProposalStore
from tests import test_meal_recipe_connection_db as fixtures
from tests.test_meal_agent import ENV, output


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable PostgreSQL')
class DerivedAlternativeConnectionTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.MealRecipeConnectionDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.MealRecipeConnectionDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.MealRecipeConnectionDatabaseTests.asyncTearDown
    selection = fixtures.MealRecipeConnectionDatabaseTests.selection
    stock_for = fixtures.MealRecipeConnectionDatabaseTests.stock_for
    water_stock = fixtures.MealRecipeConnectionDatabaseTests.water_stock
    stop_child = fixtures.MealRecipeConnectionDatabaseTests.stop_child
    detail_http = fixtures.MealRecipeConnectionDatabaseTests.detail_http
    complete_body = fixtures.MealRecipeConnectionDatabaseTests.complete_body
    recipe_path = fixtures.MealRecipeConnectionDatabaseTests.recipe_path
    detail_for = fixtures.MealRecipeConnectionDatabaseTests.detail_for

    async def asyncSetUp(self):
        await fixtures.MealRecipeConnectionDatabaseTests.asyncSetUp(self)
        self.children = [FamilyMember(household_id=self.household_id, age_group=age, sort_order=i)
                         for i, age in enumerate(('elementary', 'elementary', 'preschool', 'infant'), 2)]
        self.db.add_all(self.children)
        self.db.flush()
        self.db.add_all([MemberDislike(family_member_id=m.id, kind='flavor', name='カレー', tag_code='curry')
                         for m in self.children])
        self.db.commit()
        self.stocks = self.stock_for('R003', 'R013', quantity=100)
        self.water_stock()

    def quota(self):
        with Session(self.engine) as db:
            q = usage_service.get_quota(db, self.household_id, 'recipe')
            return q.used, q.reserved

    def choose(self, *, count=2, **slot):
        return self.selection('R003', alternatives=[{'recipe_id': str(self.recipe_ids['R013'])}] * count, **slot)

    def post(self, kind):
        before = deepcopy(self.selections)
        async def respond(client, payload, *, headers, deadline):
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            self.raw = output(deepcopy(self.selections))
            return self.raw
        with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
            response = self.client.post('/v1/meal-suggestions' if kind == 'today' else '/v1/meal-plans',
                headers=self.headers, json={} if kind == 'today' else {'mode': 'normal'})
        self.assertEqual(self.selections, before)
        self.assertEqual(self.raw['formatted']['selections'], before)
        return response

    def assert_group(self, item):
        self.assertEqual(item['servings'], 1)
        self.assertEqual(item['age_group_counts'], {'adult': 1, 'elementary': 0, 'preschool': 0})
        self.assertEqual(len(item['alternatives']), 1)
        alt = item['alternatives'][0]
        self.assertEqual(alt['member_ids'], [str(m.id) for m in self.children[:3]])
        self.assertEqual(alt['servings'], 2.4)
        self.assertEqual(alt['age_group_counts'], {'adult': 0, 'elementary': 2, 'preschool': 1})
        detail = self.detail_for(item)
        self.assertEqual(sorted(use['quantity'] for use in detail['stock_uses']), [1, 1, 4])
        self.assertEqual(detail['cooking_water_ml'], 578)
        self.assertEqual(detail['shortages'], [])
        self.assertEqual(detail['additional_ingredients'], [])
        for name in ('alternatives', 'servings', 'stock_uses', 'cooking_water_ml', 'shortages', 'additional_ingredients'):
            if name == 'alternatives':
                self.assertEqual(detail[name][0]['member_ids'], alt['member_ids'])
                self.assertEqual(detail[name][0]['servings'], alt['servings'])
            elif name in item:
                self.assertEqual(detail[name], item[name])
        self.assertEqual(detail['member_ids'], [str(self.adult.id)])
        return detail

    async def test_today_duplicate_choices_group_without_changing_independent_calculation_or_cooking(self):
        self.selections = [self.choose(), self.choose(count=1)]
        before = self.quota()[0]
        response = self.post('today')
        self.assertEqual(response.status_code, 200, response.text)
        meals = response.json()['suggestions']
        self.assertEqual(len(meals), 2)
        for item in meals:
            self.assert_group(item)
        self.assertEqual(meals[0]['stock_uses'], meals[1]['stock_uses'])
        self.assertEqual(self.quota(), (before + 1, 0))
        self.assertEqual(len(self.raw['formatted']['selections'][0]['alternatives']), 2)
        item = meals[0]
        detail = self.detail_for(item)
        path = f"/v1/recipes/{item['recipe_id']}/complete"
        body = self.complete_body(detail, key='grouped-today')
        status, completed = self.detail_http('POST', path, body)
        self.assertEqual(status, 200, completed)
        self.assertEqual(self.detail_http('POST', path, body), (200, completed))
        status, error = self.detail_http('POST', path, body | {'idempotency_key': 'another-key'})
        self.assertEqual((status, error['error']['code']), (409, 'SUGGESTION_ALREADY_COOKED'))
        for stock in self.stocks:
            with Session(self.engine) as db:
                use = next(u for u in item['stock_uses'] if u['stock_id'] == str(stock.id))
                self.assertEqual((db.get(StockItem, stock.id).quantity, db.get(StockItem, stock.id).version),
                                 (100 - use['quantity'], 2))

    async def test_three_days_nine_grouped_meals_reverse_cooking_and_cumulative_water(self):
        self.selections = [self.choose(day=d, meal=m) for d in (1, 2, 3) for m in ('breakfast', 'lunch', 'dinner')]
        before = self.quota()[0]
        response = self.post('three_days')
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertEqual((plan['status'], plan['planned_meals']), ('success', 9))
        self.assertEqual(plan['water']['cooking_required_ml'], 5202)
        self.assertEqual(sorted(u['quantity'] for u in plan['stock_usage_totals']), [9, 9, 36])
        self.assertEqual(self.quota(), (before + 1, 0))
        for item in plan['meals']:
            self.assert_group(item)
        replay = None
        for index, item in enumerate(reversed(plan['meals']), 1):
            detail = self.detail_for(item)
            self.assertTrue(all(u['stock_version'] == index for u in detail['stock_uses']))
            body = self.complete_body(detail, key=f'grouped-plan-{index}')
            path = f"/v1/recipes/{item['recipe_id']}/complete"
            status, completed = self.detail_http('POST', path, body)
            self.assertEqual(status, 200, completed)
            replay = replay or (path, body, completed)
        self.assertEqual(self.detail_http('POST', replay[0], replay[1]), (200, replay[2]))
        for stock in self.stocks:
            with Session(self.engine) as db:
                amount = next(u['quantity'] for u in plan['stock_usage_totals'] if u['stock_id'] == str(stock.id))
                self.assertEqual((db.get(StockItem, stock.id).quantity, db.get(StockItem, stock.id).version), (100 - amount, 10))

    async def test_unsupported_multiple_types_and_missing_alternative_release_and_preserve_previous_both_kinds(self):
        relation = RecipeAlternative(recipe_id=self.recipe_ids['R003'], alternative_recipe_id=self.recipe_ids['R019'],
                                     dislike_tag_code='curry')
        self.db.add(relation)
        self.db.commit()
        try:
            for kind in ('today', 'three_days'):
                slot = {'day': 1, 'meal': 'breakfast'} if kind == 'three_days' else {}
                self.selections = [self.choose(**slot)]
                first = self.post(kind)
                self.assertEqual(first.status_code, 200, first.text)
                self.assertEqual(first.json()['status'], 'success' if kind == 'today' else 'partial')
                used = self.quota()[0]
                with Session(self.engine) as db:
                    prior = MealProposalStore(db, self.household_id).get_latest(kind=kind, mode='normal').plan_id
                for case in ('multiple', 'missing', 'old_infant_field'):
                    item = self.choose(**slot)
                    if case == 'multiple':
                        item['alternatives'].append({'recipe_id': str(self.recipe_ids['R019'])})
                    elif case == 'missing':
                        item['alternatives'] = []
                    else:
                        item['alternatives'][0]['member_refs'] = ['m5']
                    self.selections = [item]
                    with self.subTest(kind=kind, case=case):
                        response = self.post(kind)
                        self.assertEqual((response.status_code, response.json()['error']['code']), (502, 'AI_OUTPUT_INVALID'))
                        self.assertEqual(self.quota(), (used, 0))
                        with Session(self.engine) as db:
                            self.assertEqual(MealProposalStore(db, self.household_id).get_latest(kind=kind, mode='normal').plan_id, prior)
        finally:
            self.db.delete(relation)
            self.db.commit()

    async def test_alternative_as_main_rejection_releases_quota_and_keeps_old_plans_both_kinds(self):
        from models import Subcategory

        # Match the diagnosis: curry is usable, while the alternative's rice/fish are absent.
        curry_id = self.db.scalar(select(Subcategory.id).where(Subcategory.code == 'retort_curry'))
        for stock in self.stocks:
            if stock.subcategory_id != curry_id:
                stock.quantity = 0
        self.db.commit()
        original_output = output
        for kind in ('today', 'three_days'):
            slot = {'day': 1, 'meal': 'breakfast'} if kind == 'three_days' else {}
            self.selections = [self.choose(**slot)]
            first = self.post(kind)
            self.assertEqual(first.status_code, 200, first.text)
            used = self.quota()[0]
            with Session(self.engine) as db:
                previous = MealProposalStore(db, self.household_id).get_latest(kind=kind, mode='normal')
                before_stocks = [(x.id, x.quantity, x.version) for x in db.scalars(select(StockItem)
                    .where(StockItem.household_id == self.household_id).order_by(StockItem.id))]
            self.selections = [self.selection('R013', **slot)]
            for ready in (True, False):
                def upstream(selections):
                    raw = original_output(selections)
                    raw['validation'] = {'idsValid': True, 'mainCandidatesValid': False}
                    raw['readyForDomainValidation'] = ready
                    return raw

                with self.subTest(kind=kind, mastra_ready=ready), mock.patch(__name__ + '.output', upstream):
                    response = self.post(kind)
                    self.assertEqual((response.status_code, response.json()['error']['code']), (502, 'AI_OUTPUT_INVALID'))
                    self.assertEqual(self.quota(), (used, 0))
                    with Session(self.engine) as db:
                        self.assertEqual(MealProposalStore(db, self.household_id).get_latest(kind=kind, mode='normal'), previous)
                        self.assertEqual([(x.id, x.quantity, x.version) for x in db.scalars(select(StockItem)
                            .where(StockItem.household_id == self.household_id).order_by(StockItem.id))], before_stocks)

    async def test_legacy_split_rows_and_null_snapshot_are_not_regrouped_on_read(self):
        self.selections = [self.choose()]
        response = self.post('today')
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()['suggestions'][0]
        with Session(self.engine) as db:
            first = db.scalar(select(MealPlanAlternative).where(MealPlanAlternative.meal_plan_item_id == int(item['suggestion_id'])))
            first.servings = Decimal('1.6')
            first.members = [m for m in first.members if m.family_member_id != self.children[2].id]
            second = MealPlanAlternative(meal_plan_item_id=first.meal_plan_item_id, recipe_id=first.recipe_id,
                servings=Decimal('0.8'), display_reason=first.display_reason,
                members=[MealPlanAlternativeMember(family_member_id=self.children[2].id)])
            db.add(second)
            # This fixture represents a legacy v1 split, not corrupted v2 data.
            row = db.get(MealPlanItem, int(item['suggestion_id']))
            snapshot = {k: v for k, v in row.calculation_snapshot.items()
                        if k not in ('age_group_counts', 'alternatives')}
            row.calculation_snapshot = dict(snapshot, schema_version=1)
            db.commit()
            legacy_ids = first.id, second.id
        detail = self.detail_for(item)
        self.assertEqual([a['servings'] for a in detail['alternatives']], [1.6, 0.8])
        self.assertEqual([a['member_ids'] for a in detail['alternatives']],
                         [[str(m.id) for m in self.children[:2]], [str(self.children[2].id)]])
        self.assertEqual(detail['stock_uses'], item['stock_uses'])
        self.assertIsNone(detail['age_group_counts'])
        self.assertTrue(all(a['age_group_counts'] is None for a in detail['alternatives']))
        with Session(self.engine) as db:
            db.get(MealPlanItem, int(item['suggestion_id'])).calculation_snapshot = null()
            db.commit()
            saved = MealProposalStore(db, self.household_id).get_suggestion(item['suggestion_id'])
            self.assertIsNone(saved.calculation_snapshot)
            self.assertEqual([a.servings for a in saved.alternatives], [Decimal('1.6'), Decimal('0.8')])
            self.assertEqual(tuple(db.scalars(select(MealPlanAlternative.id).where(
                MealPlanAlternative.meal_plan_item_id == int(item['suggestion_id'])).order_by(MealPlanAlternative.id))), legacy_ids)
        detail = self.detail_for(item)
        self.assertIsNone(detail['member_ids'])
        self.assertEqual([a['servings'] for a in detail['alternatives']], [1.6, 0.8])

    async def test_grouping_retains_known_shortage_and_unknown_quantity_without_zero_substitution(self):
        for stock in self.stocks:
            stock.quantity = 1
        self.db.commit()
        self.selections = [self.choose()]
        response = self.post('today')
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()['suggestions'][0]
        detail = self.detail_for(item)
        self.assertEqual(len(detail['alternatives']), 1)
        missing = next(s for s in detail['shortages'] if s['name'] == 'アルファ米(わかめご飯)')
        self.assertEqual((missing['missing_quantity'], missing['calculation_status']), (2.4, 'verified'))
        self.assertTrue(any(a['name'] == missing['name'] for a in item['additional_ingredients']))
        alpha = next(s for s in self.stocks if s.subcategory_id == self.db.scalar(
            select(Subcategory.id).where(Subcategory.code == 'alpha_rice')))
        alpha.quantity_type, alpha.quantity, alpha.unit_id, alpha.remaining_level = 'bulk', None, None, 'full'
        self.db.commit()
        before = self.quota()[0]
        response = self.post('today')
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()['suggestions'][0]
        detail = self.detail_for(item)
        use = next(u for u in detail['stock_uses'] if u['stock_id'] == str(alpha.id))
        self.assertIsNone(use['quantity'])
        unknown = next(s for s in detail['shortages'] if s['name'] == 'アルファ米(わかめご飯)')
        self.assertEqual(unknown['calculation_status'], 'unknown')
        self.assertIsNone(unknown['missing_quantity'])
        self.assertEqual(self.quota(), (before + 1, 0))
