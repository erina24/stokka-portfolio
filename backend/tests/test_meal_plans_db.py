"""Real plan calculation, persistence and #151 usage on disposable PostgreSQL."""

import os
import unittest
from decimal import Decimal
from unittest import mock

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from core.errors import ApiException
from models import (FamilyMember, MealPlan, MemberDislike, Recipe, RecipeIngredient, StockItem, Subcategory,
                    SuggestionUse, Unit)
from services.meal_proposal_storage import MealProposalStore
from services.meal_suggestions_service import MealSuggestionsService
from services import usage_service
from tests import test_meal_suggestions_db as fixtures


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable TEST_DATABASE_URL')
class ThreeDayPublicDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.TodayPublicDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.TodayPublicDatabaseTests.asyncTearDown
    selection = fixtures.TodayPublicDatabaseTests.selection
    stock_for = fixtures.TodayPublicDatabaseTests.stock_for
    water_stock = fixtures.TodayPublicDatabaseTests.water_stock
    slots = [(d, m) for d in (1, 2, 3) for m in ('breakfast', 'lunch', 'dinner')]

    async def asyncSetUp(self):
        await fixtures.TodayPublicDatabaseTests.asyncSetUp(self)
        self.public_service = MealSuggestionsService(integration=self.service)
        self.selections = [self.selection('R019', day=1, meal='breakfast')]

    async def plan(self, mode='normal'):
        from core.meal_context import verify_context
        from services.mastra_client import MastraHttpClient
        from services.meal_agent_scope import scoped_search
        from tests.test_meal_agent import ENV, output
        async def respond(client, payload, *, headers, deadline):
            self.assertEqual(payload['kind'], 'three_days')
            self.assertEqual(payload['mode'], mode)
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            return output(self.selections)
        with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
            return await self.public_service.generate_plan(self.user, mode=mode)

    def quota(self):
        with Session(self.engine) as db:
            q = usage_service.get_quota(db, self.household_id, 'recipe')
            return q.used, q.reserved

    def set_test_recipe_cook_minutes(self, code, minutes):
        recipe = self.db.get(Recipe, self.recipe_ids[code])
        original_minutes = recipe.cook_minutes
        self.addCleanup(self.restore_recipe_cook_minutes, recipe.id, original_minutes)
        recipe.cook_minutes = minutes
        self.db.commit()
        return recipe

    def restore_recipe_cook_minutes(self, recipe_id, minutes):
        with Session(self.engine) as db:
            db.get(Recipe, recipe_id).cook_minutes = minutes
            db.commit()

    def selections_for(self, count, code='R019'):
        return [self.selection(code, day=d, meal=m) for d, m in self.slots[:count]]

    async def test_nine_partial_and_not_found_match_slots_and_quota(self):
        self.stock_for('R019', quantity=100)
        for count, status in ((9, 'success'), (8, 'partial'), (1, 'partial'), (0, 'not_found')):
            before = self.quota()[0]
            self.selections = self.selections_for(count)
            response = await self.plan()
            self.assertEqual((response.status, response.requested_meals, response.planned_meals), (status, 9, count))
            self.assertEqual([(m.day, m.meal) for m in response.meals], self.slots[:count])
            self.assertTrue(all(m.age_group_counts.model_dump() == {
                'adult': 1, 'elementary': 0, 'preschool': 0,
            } for m in response.meals))
            self.assertEqual(len(response.unfilled_slots), 9 - count)
            self.assertEqual(self.quota(), (before + (count > 0), 0))
            with Session(self.engine) as db:
                saved = MealProposalStore(db, self.household_id).get_plan(response.plan_id)
                self.assertEqual(saved.status, status)
                self.assertEqual([i.suggestion_id for i in saved.items], [m.suggestion_id for m in response.meals])
                self.assertEqual(db.get(MealPlan, int(response.plan_id)).mode, 'normal')
            self.assertIsNone(response.baby_stocks)
        with Session(self.engine) as db:
            self.assertEqual(set(db.scalars(select(SuggestionUse.kind).where(SuggestionUse.household_id == self.household_id))),
                             {'three_days'})

    async def test_time_filtered_tool_keeps_nine_partial_and_not_found_quota_contract(self):
        from models import Household
        from core.meal_context import verify_context
        from services.mastra_client import MastraHttpClient
        from services.meal_agent_scope import scoped_search
        from tests.test_meal_agent import ENV, output

        stocks = self.stock_for('R019', 'R019-alpha_rice', quantity=100)
        alpha_rice = self.set_test_recipe_cook_minutes('R019-alpha_rice', 20)
        from schemas.recipe_search import RecipeSearchCriteria
        from services.recipe_search_service import RecipeSearchService
        stock_codes = list(
            self.db.scalars(
                select(Subcategory.code)
                .join(StockItem, StockItem.subcategory_id == Subcategory.id)
                .where(StockItem.id.in_([stock.id for stock in stocks]))
            )
        )
        unfiltered = RecipeSearchService(self.db).search(RecipeSearchCriteria(
            stock_subcategory_codes=stock_codes, mode='no_fire',
        ))
        self.assertIn(str(alpha_rice.id), [recipe.id for recipe in unfiltered.recipes])
        self.assertEqual(alpha_rice.cook_minutes, 20)

        self.db.get(Household, self.household_id).cooking_time_minutes = 10
        self.db.commit()
        calls = []

        async def respond(client, payload, *, headers, deadline):
            self.assertEqual(payload['cooking_time_minutes'], 10)
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                found = scoped_search(db, context)
            self.assertTrue(found.candidate_ids)
            self.assertTrue(all(r.cook_minutes <= 10 for r in found.recipes))
            self.assertNotIn(str(alpha_rice.id), found.candidate_ids)
            self.assertNotIn(str(alpha_rice.id), [r.id for r in found.recipes])
            self.assertNotIn(str(alpha_rice.id), [r.alternative_recipe_id for r in found.alternative_relations])
            self.assertIn(str(self.recipe_ids['R019']), found.candidate_ids)
            calls.append(found)
            return output(self.selections)  # Model boundary only is mocked.

        with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
            for count, status in ((9, 'success'), (1, 'partial'), (0, 'not_found')):
                with self.subTest(count=count):
                    before = self.quota()[0]
                    self.selections = self.selections_for(count)
                    result = await self.public_service.generate_plan(self.user, mode='no_fire')
                    self.assertEqual((result.status, result.planned_meals), (status, count))
                    self.assertEqual(len(result.unfilled_slots), 9 - count)
                    self.assertEqual(self.quota(), (before + (count > 0), 0))
        self.assertEqual(len(calls), 3)

    async def test_selecting_filtered_out_time_variant_releases_quota_and_keeps_previous_plan(self):
        from models import Household
        self.stock_for('R019', 'R019-alpha_rice', quantity=100)
        alpha_rice = self.set_test_recipe_cook_minutes('R019-alpha_rice', 20)
        self.assertEqual(alpha_rice.cook_minutes, 20)
        self.db.get(Household, self.household_id).cooking_time_minutes = 10
        self.db.commit()
        previous = await self.plan('no_fire')
        self.selections = self.selections_for(1, code='R019-alpha_rice')
        with self.assertRaises(ApiException) as error:
            await self.plan('no_fire')
        self.assertEqual((error.exception.status_code, error.exception.code), (502, 'AI_OUTPUT_INVALID'))
        self.assertEqual(self.quota(), (1, 0))
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_latest(kind='three_days', mode='no_fire')
            self.assertEqual(saved.plan_id, previous.plan_id)

    async def test_short_stock_retains_all_selected_meals_and_cumulative_consumption(self):
        stocks = self.stock_for('R019', quantity=1)
        self.selections = self.selections_for(9)
        response = await self.plan()
        self.assertEqual(response.status, 'success')
        self.assertEqual(response.planned_meals, 9)
        self.assertTrue(response.shortages)
        self.assertTrue(all(s.missing_quantity is not None and s.missing_quantity > 0 for s in response.shortages))
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_plan(response.plan_id)
            for stock in stocks:
                total = sum(use.quantity or 0 for i in saved.items for use in i.stock_uses if use.stock_id == str(stock.id))
                self.assertLessEqual(total, 1)
                self.assertEqual(db.get(StockItem, stock.id).quantity, 1)  # proposal does not decrement

    async def test_shortage_messages_localize_meals_units_and_trim_decimal_zeroes(self):
        stocks = self.stock_for('R019', quantity=1)
        self.db.add(FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=2))
        can_id = self.db.scalar(select(Unit.id).where(Unit.code == 'can'))
        can_stock = next(stock for stock in stocks if stock.unit_id == can_id)
        self.db.delete(can_stock)
        can_ingredient = self.db.scalar(select(RecipeIngredient).where(
            RecipeIngredient.recipe_id == self.recipe_ids['R019'], RecipeIngredient.unit_id == can_id))
        can_ingredient.amount = Decimal('0.60')
        self.db.commit()
        self.selections = self.selections_for(3)

        response = await self.plan()

        self.assertEqual([meal.meal for meal in response.meals], ['breakfast', 'lunch', 'dinner'])
        messages = [shortage.message for shortage in response.shortages]
        for label in ('朝食', '昼食', '夕食'):
            self.assertTrue(any(f'1日目 {label}:' in message for message in messages), messages)
        self.assertTrue(any('2個必要です' in message for message in messages), messages)
        self.assertTrue(any('2缶必要です' in message for message in messages), messages)
        self.assertTrue(any(
            shortage.missing_quantity == Decimal('1.8') and shortage.unit_code == 'piece'
            for shortage in response.shortages))
        self.assertTrue(any(
            shortage.missing_quantity == Decimal('1.08') and shortage.unit_code == 'can'
            for shortage in response.shortages))
        self.assertFalse(any('breakfast' in message or 'lunch' in message or 'dinner' in message
                             for message in messages), messages)

    async def test_unit_lookup_failures_preserve_plan_and_release_quota(self):
        from services.meal_display import MissingUnitMasterError

        self.stock_for('R019', quantity=100)
        previous = await self.plan()
        self.assertEqual(self.quota(), (1, 0))

        failures = (
            ('missing_master', lambda: MissingUnitMasterError({'can'})),
            ('database_error', lambda: SQLAlchemyError('synthetic database failure')),
        )
        for label, make_error in failures:
            with self.subTest(failure=label):
                with mock.patch('services.meal_proposal_integration.load_unit_names',
                                side_effect=make_error()):
                    with self.assertRaises(ApiException) as error:
                        await self.plan()
                self.assertEqual((error.exception.status_code, error.exception.code),
                                 (500, 'INTERNAL_SERVER_ERROR'))
                self.assertEqual(self.quota(), (1, 0))
                with Session(self.engine) as db:
                    saved = MealProposalStore(db, self.household_id).get_latest(
                        kind='three_days', mode='normal')
                    self.assertEqual(saved.plan_id, previous.plan_id)

    async def test_unknown_bulk_is_bound_without_inventing_quantity_or_later_availability(self):
        stocks = self.stock_for('R019')
        bulk = stocks[0]
        bulk.quantity_type, bulk.quantity, bulk.unit_id, bulk.remaining_level = 'bulk', None, None, 'half'
        self.db.commit()
        self.selections = self.selections_for(2)
        response = await self.plan()
        self.assertEqual(response.status, 'partial')
        total = next(s for s in response.stock_usage_totals if s.stock_id == str(bulk.id))
        self.assertIsNone(total.quantity)
        self.assertEqual(total.calculation_status, 'unknown')
        self.assertTrue(any(s.calculation_status == 'unknown' and s.missing_quantity is None for s in response.shortages))
        unknown_messages = [s.message for s in response.shortages if s.calculation_status == 'unknown']
        self.assertTrue(any('1日目 朝食:' in message and '量を確認し' in message
                            for message in unknown_messages), unknown_messages)
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_plan(response.plan_id)
            for item in saved.items:
                use = next(u for u in item.stock_uses if u.stock_id == str(bulk.id))
                self.assertIsNone(use.quantity)

    async def test_cooking_water_is_unrounded_per_meal_and_ceiled_after_total(self):
        from decimal import Decimal
        recipe = self.db.get(Recipe, self.recipe_ids['R019'])
        original = (recipe.servings, recipe.uses_cooking_water, recipe.cooking_water_ml)
        recipe.servings, recipe.uses_cooking_water, recipe.cooking_water_ml = 3, True, 1
        self.db.commit()
        self.stock_for('R019')
        self.water_stock()
        self.selections = self.selections_for(3)
        try:
            response = await self.plan()
            self.assertTrue(all(Decimal('0') < m.cooking_water_ml < Decimal('1') for m in response.meals))
            self.assertEqual(response.water.cooking_required_ml, 1)
            self.assertEqual(response.water.reference_required_ml, 9000)
            with Session(self.engine) as db:
                self.assertEqual(db.get(MealPlan, int(response.plan_id)).cooking_water_ml, 1)
        finally:
            recipe.servings, recipe.uses_cooking_water, recipe.cooking_water_ml = original
            self.db.commit()

    async def test_unknown_water_keeps_known_subtotal_and_does_not_reject_proposal(self):
        self.stock_for('R019')
        self.water_stock()
        self.water_stock(None)
        response = await self.plan()
        self.assertIsNone(response.water.stock_available_ml)
        self.assertIsNone(response.water.shortage_ml)
        self.assertEqual(response.water.stock_known_ml, 20000)
        self.assertEqual(response.water.calculation_status, 'partial')
        self.assertEqual(response.water.cooking_required_ml, 0)

    async def test_baby_inventory_null_empty_units_and_unknown_quantity(self):
        self.selections = []
        self.assertIsNone((await self.plan()).baby_stocks)
        infant = FamilyMember(household_id=self.household_id, age_group='infant')
        self.db.add(infant)
        self.db.commit()
        self.assertEqual((await self.plan()).baby_stocks, [])
        from datetime import date
        minor = self.db.scalar(select(Subcategory).where(Subcategory.code == 'infant_formula'))
        units = dict(self.db.execute(select(Unit.code, Unit.id)).all())
        self.db.add_all([StockItem(household_id=self.household_id, name='テスト乳幼児在庫',
                                  category_id=minor.category_id, subcategory_id=minor.id, quantity_type='count',
                                  quantity=qty, unit_id=units[unit], expires_on=date(2090, 1, 1),
                                  expiry_precision='day', expiry_type='best_before')
                         for qty, unit in ((2, 'bottle'), (3, 'bottle'), (1, 'pack'))])
        self.db.add(StockItem(household_id=self.household_id, name='テスト量不明', category_id=minor.category_id,
                             subcategory_id=minor.id, quantity_type='bulk', remaining_level='full',
                             expires_on=date(2090, 1, 1), expiry_precision='day', expiry_type='best_before'))
        self.db.commit()
        response = await self.plan()
        amounts = {i.unit_code: i.quantity for i in response.baby_stocks}
        self.assertEqual(amounts, {'bottle': 5, 'pack': 1, None: None})
        self.assertEqual(response.member_count, 2)
        self.assertEqual(response.water.reference_required_ml, 18000)

    async def test_bad_slots_or_equipment_is_error_and_old_plan_and_quota_are_preserved(self):
        self.stock_for('R019')
        old = await self.plan()
        for selections in ([self.selections[0]] * 2, [self.selection('R019', day=4, meal='breakfast')]):
            self.selections = selections
            with self.assertRaises(ApiException) as error:
                await self.plan()
            self.assertEqual(error.exception.code, 'AI_OUTPUT_INVALID')
            self.assertEqual(self.quota(), (1, 0))
        with Session(self.engine) as db:
            self.assertEqual(MealProposalStore(db, self.household_id).get_latest(kind='three_days', mode='normal').plan_id,
                             old.plan_id)

    async def test_recipient_validation_error_aborts_three_day_plan_without_using_quota(self):
        self.stock_for('R019', 'R003')
        old = await self.plan()
        other = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2)
        self.db.add(other)
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=other.id, kind='flavor', name='カレー', tag_code='curry'))
        self.db.commit()
        before = self.quota()
        self.assertEqual(before, (1, 0))
        self.selections = [
            self.selection('R019', day=1, meal='breakfast'),
            self.selection('R003', day=1, meal='lunch'),
        ]

        with self.assertRaises(ApiException) as error:
            await self.plan()

        self.assertEqual(error.exception.code, 'AI_OUTPUT_INVALID')
        self.assertEqual(self.quota(), before)
        with Session(self.engine) as db:
            current = MealProposalStore(db, self.household_id).get_latest(kind='three_days', mode='normal')
            self.assertEqual(current.plan_id, old.plan_id)

    async def test_all_request_modes_are_preserved(self):
        self.stock_for('R019')
        for mode in ('normal', 'no_fire', 'no_cooking_water'):
            response = await self.plan(mode)
            self.assertEqual(response.mode, mode)
            self.assertEqual(response.status, 'partial')
        self.assertEqual(self.quota(), (3, 0))


    async def test_alternative_members_servings_and_infant_reference_are_separate(self):
        from decimal import Decimal
        from models import MemberDislike
        child = FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=2)
        infant = FamilyMember(household_id=self.household_id, age_group='infant', sort_order=3)
        self.db.add_all([child, infant])
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=child.id, kind='flavor', name='カレー', tag_code='curry'))
        self.db.commit()
        self.stock_for('R014', 'R012')
        self.water_stock()
        self.selections = [self.selection('R014', day=1, meal='lunch', alternatives=[
            {'recipe_id': str(self.recipe_ids['R012'])},
        ])]
        response = await self.plan()
        meal = response.meals[0]
        self.assertEqual(meal.servings, Decimal('1'))
        self.assertEqual(meal.alternatives[0].servings, Decimal('0.8'))
        self.assertEqual(meal.alternatives[0].member_ids, [str(child.id)])
        self.assertEqual(meal.age_group_counts.model_dump(), {'adult': 1, 'elementary': 0, 'preschool': 0})
        self.assertEqual(meal.alternatives[0].age_group_counts.model_dump(),
                         {'adult': 0, 'elementary': 0, 'preschool': 1})
        self.assertEqual(response.member_count, 3)
        self.assertEqual(response.water.reference_required_ml, 27000)

    async def test_main_age_group_counts_use_proposal_time_family_and_ignore_infants(self):
        from decimal import Decimal

        members = [
            FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2),
            FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=3),
            FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=4),
            FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=5),
            FamilyMember(household_id=self.household_id, age_group='infant', sort_order=6),
        ]
        self.db.add_all(members)
        self.db.commit()
        self.stock_for('R019')

        first = await self.plan()
        self.assertEqual(first.status, 'partial')
        self.assertEqual(first.member_count, 6)
        self.assertEqual(first.meals[0].servings, Decimal('4.4'))
        self.assertEqual(first.meals[0].age_group_counts.model_dump(),
                         {'adult': 2, 'elementary': 2, 'preschool': 1})

        # A later family edit must not change the already returned proposal data.
        self.db.get(FamilyMember, self.adult.id).age_group = 'elementary'
        self.db.commit()
        self.assertEqual(first.meals[0].age_group_counts.model_dump(),
                         {'adult': 2, 'elementary': 2, 'preschool': 1})

        second = await self.plan()
        self.assertEqual(second.meals[0].servings, Decimal('4.2'))
        self.assertEqual(second.meals[0].age_group_counts.model_dump(),
                         {'adult': 1, 'elementary': 3, 'preschool': 1})

    async def test_multiple_alternatives_partition_members_without_double_counting(self):
        from decimal import Decimal
        from models import MemberDislike

        elementary_one = FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=2)
        elementary_two = FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=3)
        preschool = FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=4)
        infant = FamilyMember(household_id=self.household_id, age_group='infant', sort_order=5)
        self.db.add_all([elementary_one, elementary_two, preschool, infant])
        self.db.flush()
        self.db.add_all([
            MemberDislike(family_member_id=member.id, kind='flavor', name='カレー', tag_code='curry')
            for member in (elementary_one, elementary_two, preschool)
        ])
        self.db.commit()
        self.stock_for('R003', 'R013')
        alternative_id = str(self.recipe_ids['R013'])
        self.selections = [self.selection('R003', day=1, meal='dinner', alternatives=[
            {'recipe_id': alternative_id},
            {'recipe_id': alternative_id},
        ])]

        response = await self.plan()
        meal = response.meals[0]
        self.assertEqual(meal.age_group_counts.model_dump(), {'adult': 1, 'elementary': 0, 'preschool': 0})
        self.assertEqual([a.age_group_counts.model_dump() for a in meal.alternatives], [
            {'adult': 0, 'elementary': 2, 'preschool': 1},
        ])
        self.assertEqual([a.member_ids for a in meal.alternatives],
                         [[str(elementary_one.id), str(elementary_two.id), str(preschool.id)]])
        self.assertEqual(meal.servings, 1)
        self.assertEqual([a.servings for a in meal.alternatives], [Decimal('2.4')])

        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_plan(response.plan_id)
            main_member_ids = set(saved.items[0].calculation_snapshot.member_ids)
        alternative_member_ids = {member_id for alt in meal.alternatives for member_id in alt.member_ids}
        self.assertFalse(main_member_ids & alternative_member_ids)
        expected = {
            str(member.id) for member in self.db.scalars(
                select(FamilyMember).where(
                    FamilyMember.household_id == self.household_id,
                    FamilyMember.age_group != 'infant',
                )
            )
        }
        self.assertEqual(main_member_ids | alternative_member_ids, expected)

    async def test_all_infant_family_keeps_existing_empty_plan_behavior(self):
        self.adult.age_group = 'infant'
        self.db.commit()
        self.selections = []

        response = await self.plan()

        self.assertEqual((response.status, response.planned_meals, response.member_count), ('not_found', 0, 1))
        self.assertEqual(response.meals, [])
        self.assertEqual(response.water.reference_required_ml, 9000)
        self.assertEqual(response.baby_stocks, [])

    async def test_other_household_generates_its_own_plan_and_allocations(self):
        from uuid import uuid4
        from core.auth import CurrentUser
        from models import Household
        from sqlalchemy import delete
        from services.account_repository import SqlAccountRepository
        stocks = self.stock_for('R019')
        first = await self.plan()
        uid = 'plan-other-' + uuid4().hex
        account, _ = SqlAccountRepository(self.db).create_if_absent(uid, None)
        self.db.get(Household, account.household_id).cooking_time_minutes = 30
        self.db.add_all([
            FamilyMember(household_id=account.household_id, age_group='adult'),
            FamilyMember(household_id=account.household_id, age_group='elementary'),
            FamilyMember(household_id=account.household_id, age_group='infant'),
        ])
        ids = []
        for original in stocks:
            copied = StockItem(household_id=account.household_id, name='他家庭の合成在庫',
                               category_id=original.category_id, subcategory_id=original.subcategory_id,
                               quantity_type='count', quantity=9, unit_id=original.unit_id,
                               expires_on=original.expires_on, expiry_precision='day', expiry_type='best_before')
            self.db.add(copied)
            self.db.flush()
            ids.append(str(copied.id))
        self.db.commit()
        before = self.user
        try:
            self.user = CurrentUser(uid, None)
            second = await self.plan()
            self.assertEqual(first.meals[0].age_group_counts.model_dump(),
                             {'adult': 1, 'elementary': 0, 'preschool': 0})
            self.assertEqual(second.meals[0].age_group_counts.model_dump(),
                             {'adult': 1, 'elementary': 1, 'preschool': 0})
            self.assertEqual(second.member_count, 3)
            self.assertEqual({t.stock_id for t in second.stock_usage_totals}, set(ids))
            self.assertNotEqual(second.plan_id, first.plan_id)
            with Session(self.engine) as db:
                self.assertIsNone(MealProposalStore(db, self.household_id).get_plan(second.plan_id))
                self.assertIsNone(MealProposalStore(db, account.household_id).get_plan(first.plan_id))
        finally:
            self.user = before
            self.db.rollback()
            self.db.execute(delete(Household).where(Household.id == account.household_id))
            self.db.commit()

    async def test_equipment_violation_does_not_save_or_count(self):
        self.stock_for('R019')
        recipe = self.db.get(Recipe, self.recipe_ids['R019'])
        old = await self.plan()
        previous = recipe.uses_fire
        recipe.uses_fire = True
        self.db.commit()
        try:
            with self.assertRaises(ApiException) as error:
                await self.plan('no_fire')
            self.assertEqual(error.exception.code, 'AI_OUTPUT_INVALID')
            self.assertEqual(self.quota(), (1, 0))
            with Session(self.engine) as db:
                self.assertEqual(MealProposalStore(db, self.household_id).get_plan(old.plan_id).status, 'partial')
        finally:
            recipe.uses_fire = previous
            self.db.commit()


    async def test_unagreed_box_fractional_consumption_is_unknown_in_every_meal(self):
        from decimal import Decimal
        child = self.db.get(FamilyMember, self.adult.id)
        child.age_group = 'preschool'
        self.db.commit()
        # Test-only master/stock units preserve the unagreed box regression;
        # count-managed bags now use the agreed integer ceiling instead.
        stocks = self.stock_for('R026', quantity=1)
        target = next(stock for stock in stocks if self.db.get(Unit, stock.unit_id).code == 'bag')
        ingredient = self.db.scalar(select(RecipeIngredient).where(
            RecipeIngredient.recipe_id == self.recipe_ids['R026'], RecipeIngredient.unit_id == target.unit_id))
        original_unit = ingredient.unit_id
        target.unit_id = self.db.scalar(select(Unit.id).where(Unit.code == 'box'))
        ingredient.unit_id = target.unit_id
        self.db.commit()
        try:
            self.selections = self.selections_for(2, code='R026')
            response = await self.plan()
            total = next(value for value in response.stock_usage_totals if value.stock_id == str(target.id))
            self.assertIsNone(total.quantity)
            self.assertEqual(total.calculation_status, 'unknown')
            self.assertTrue(all(meal.servings == Decimal('0.8') for meal in response.meals))
            with Session(self.engine) as db:
                saved = MealProposalStore(db, self.household_id).get_plan(response.plan_id)
                for item in saved.items:
                    self.assertIsNone(next(use for use in item.stock_uses if use.stock_id == str(target.id)).quantity)
        finally:
            ingredient.unit_id = original_unit
            self.db.commit()

    async def test_all_water_capacities_unknown_but_recipe_water_is_known(self):
        self.stock_for('R019')
        self.water_stock(None)
        response = await self.plan()
        self.assertIsNone(response.water.stock_available_ml)
        self.assertEqual(response.water.stock_known_ml, 0)
        self.assertEqual(response.water.cooking_required_ml, 0)
        self.assertEqual(response.water.calculation_status, 'partial')
