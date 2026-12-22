"""Agent boundary mocked; real search, official 90 recipes, calculations and DB."""

from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
import re
import unittest
from unittest import mock
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, delete, null, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from core.auth import CurrentUser
from core.errors import ApiException
from core.meal_context import verify_context
from core.meal_deadline import MealWorkCancelled
from models import (FamilyMember, FoodTag, Household, ItemTemplate, MemberDislike, Recipe, RecipeIngredient,
                    RecipeAlternative, RecipeTag, StockItem, Subcategory, Unit)
from services.account_repository import SqlAccountRepository
from services.meal_agent_scope import scoped_search
from services.meal_proposal_storage import MealProposalStore
from tests.cache_test_support import isolate_recipe_search_cache
from tests.test_meal_agent import ENV, output

URL = os.getenv('TEST_DATABASE_URL')


@unittest.skipUnless(URL, 'Requires disposable TEST_DATABASE_URL')
class MealProposalIntegrationDatabaseTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config
        from seed import (load_food_tags, load_item_templates, load_recipes,
                          upsert_food_tags, upsert_item_templates, upsert_recipes)
        cls.engine = create_engine(URL.replace('postgresql://', 'postgresql+psycopg://'))
        with mock.patch.dict(os.environ, {'DATABASE_URL': URL}):
            command.upgrade(Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini')), 'head')
        with Session(cls.engine) as db, db.begin():
            cls.prior_recipes = set(db.scalars(select(Recipe.id)))
            prior_templates = set(db.scalars(select(ItemTemplate.id)))
            prior_tags = set(db.scalars(select(FoodTag.code)))
            upsert_food_tags(db, load_food_tags())
            upsert_item_templates(db, load_item_templates())
            recipes, alternatives = load_recipes()
            upsert_recipes(db, recipes, alternatives)
            cls.seed_ids = set(db.scalars(select(Recipe.id))) - cls.prior_recipes
            cls.seed_templates = set(db.scalars(select(ItemTemplate.id))) - prior_templates
            cls.seed_tags = set(db.scalars(select(FoodTag.code))) - prior_tags
            cls.recipe_ids = dict(db.execute(select(Recipe.code, Recipe.id)).all())

    @classmethod
    def tearDownClass(cls):
        with Session(cls.engine) as db, db.begin():
            db.execute(delete(Recipe).where(Recipe.id.in_(cls.seed_ids)))
            db.execute(delete(ItemTemplate).where(ItemTemplate.id.in_(cls.seed_templates)))
            db.execute(delete(FoodTag).where(FoodTag.code.in_(cls.seed_tags)))
        cls.engine.dispose()

    async def asyncSetUp(self):
        isolate_recipe_search_cache(self)
        from services.meal_proposal_integration import MealProposalService
        self.env = mock.patch.dict(os.environ, ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.uid = 'integration-' + uuid4().hex
        self.account, _ = SqlAccountRepository(self.db).create_if_absent(self.uid, None)
        self.household_id = self.account.household_id
        self.adult = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=1)
        self.db.add(self.adult)
        self.db.commit()
        self.user = CurrentUser(self.uid, None)
        self.service = MealProposalService(session_factory=lambda: Session(self.engine, expire_on_commit=False))
        self.selections = [self.selection('R019')]
        self.calls = []

    async def asyncTearDown(self):
        self.db.rollback()
        self.db.execute(delete(Household).where(Household.id == self.household_id))
        self.db.commit()

    def selection(self, code, **extra):
        return {'recipe_id': str(self.recipe_ids[code]), 'reason': '期限の近い登録在庫を使用', 'alternatives': [], **extra}

    def stock_for(self, *codes, quantity=9):
        ingredients = self.db.scalars(select(RecipeIngredient).where(
            RecipeIngredient.recipe_id.in_([self.recipe_ids[c] for c in codes]), RecipeIngredient.from_stock.is_(True),
        )).all()
        stocks = []
        for sub, unit in dict.fromkeys((row.subcategory_id, row.unit_id) for row in ingredients):
            category = next(row.category_id for row in ingredients if row.subcategory_id == sub)
            # A real count stock requires a unit even when the recipe's unit is
            # unknown. This does not fill the missing registered recipe amount.
            unit = unit or self.db.scalar(select(Unit.id).where(Unit.code == 'piece'))
            row = StockItem(household_id=self.household_id, name='統合テスト在庫', category_id=category,
                            subcategory_id=sub, quantity_type='count', quantity=quantity, unit_id=unit,
                            expires_on=date(2090, 1, 1), expiry_precision='day', expiry_type='best_before')
            self.db.add(row)
            stocks.append(row)
        self.db.commit()
        return stocks

    def water_stock(self, content=Decimal('2000')):
        sub = self.db.scalar(select(Subcategory).where(Subcategory.code == 'drinking_water'))
        unit = self.db.scalar(select(Unit.id).where(Unit.code == 'bottle'))
        row = StockItem(household_id=self.household_id, name='テスト水', category_id=sub.category_id,
                        subcategory_id=sub.id, quantity_type='count', quantity=10, unit_id=unit,
                        content_amount=content, content_unit='ml' if content is not None else None,
                        expires_on=date(2090, 1, 1), expiry_precision='day', expiry_type='best_before')
        self.db.add(row)
        self.db.commit()
        return row

    async def generate(self, *, kind='today', mode='normal', before_response=None, result_builder=None):
        from services.mastra_client import MastraHttpClient

        async def respond(_client, payload, *, headers, deadline):
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                found = scoped_search(db, context)
            self.calls.append((deepcopy(payload), found))
            if before_response:
                before_response()
            return output(deepcopy(self.selections))

        with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
            return await self.service.generate(self.user, kind=kind, mode=mode, result_builder=result_builder)

    async def generate_with_diagnostic(self, code, check):
        logger = logging.getLogger('services.meal_proposal_integration')
        with mock.patch.object(logger, 'disabled', False):
            with self.assertLogs('services.meal_proposal_integration', level='WARNING') as logs:
                result = await self.generate()

        self.assertEqual(len(logs.output), 1)
        message = logs.output[0]
        self.assertEqual(
            message,
            'WARNING:services.meal_proposal_integration:'
            f'Meal proposal domain validation failed: code={code} check={check} '
            f'request_id={result.request_id}',
        )
        self.assertRegex(
            result.request_id,
            r'^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$',
        )
        self.assertEqual(result.diagnostics, (code,))
        return result, logs.output[0]

    async def test_today_real_seed_search_to_calculation_snapshot_and_retrieval(self):
        stocks = self.stock_for('R019', quantity=1)
        self.selections *= 2
        result = await self.generate()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.recipe_ids), 90)
        self.assertEqual(result.domain_status, 'verified')
        self.assertEqual(result.raw_agent['formatted']['selections'], self.selections)
        self.assertEqual(len(result.saved.items), 2)
        for calc in result.calculations:
            self.assertEqual(calc.dishes[0].ingredients[1].required_amount, Decimal('0.5'))
            self.assertEqual(sum(u.amount for u in calc.stock_usage_totals), Decimal('2'))
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_latest(kind='today', mode='normal')
            self.assertEqual(saved, result.saved)
            self.assertTrue(all(u.quantity == 1 for item in saved.items for u in item.stock_uses))
            for row in stocks:
                current = db.get(StockItem, row.id)
                self.assertEqual((current.quantity, current.version), (1, 1))
        serialized = json.dumps(self.calls[0][0])
        self.assertNotIn(self.uid, serialized)
        self.assertNotIn('統合テスト在庫', serialized)

    async def test_nine_meals_round_each_meal_and_share_cumulative_inventory(self):
        self.stock_for('R019', quantity=9)
        self.selections = [self.selection('R019', day=d, meal=m) for d in range(1, 4)
                           for m in ('breakfast', 'lunch', 'dinner')]
        result = await self.generate(kind='three_days')
        self.assertEqual(result.domain_status, 'verified')
        self.assertEqual(result.saved.planned_meals, 9)
        self.assertEqual(result.saved.status, 'success')
        uses = {}
        for item in result.saved.items:
            for use in item.stock_uses:
                uses[use.stock_id] = uses.get(use.stock_id, 0) + use.quantity
        self.assertEqual(sorted(uses.values()), [9, 9])
        self.assertEqual(result.water[0].reference_ml, Decimal('9000'))
        self.assertEqual(result.water[0].cooking_water_ml, Decimal('0'))

    async def test_insufficient_cumulative_stock_keeps_candidates_and_exposes_shortfall(self):
        self.stock_for('R019', quantity=8)
        first = await self.generate()
        self.selections = [self.selection('R019', day=d, meal=m) for d in range(1, 4)
                           for m in ('breakfast', 'lunch', 'dinner')]
        result = await self.generate(kind='three_days')
        self.assertEqual(result.domain_status, 'verified')
        self.assertEqual(result.saved.planned_meals, 9)
        self.assertEqual(len(result.raw_agent['formatted']['selections']), 9)
        self.assertTrue(any(i.shortage_amount > 0 for d in result.calculations[-1].dishes for i in d.ingredients))
        self.assertIsNotNone(MealProposalStore(self.db, self.household_id).get_plan(first.saved.plan_id))

    async def test_partial_has_explicit_slots_and_not_found_preserves_empty_answer(self):
        self.stock_for('R019')
        self.selections = [self.selection('R019', day=2, meal='dinner')]
        partial = await self.generate(kind='three_days')
        self.assertEqual(partial.saved.status, 'partial')
        self.assertEqual((partial.saved.items[0].day, partial.saved.items[0].meal), (2, 'dinner'))
        self.assertEqual(len(partial.saved.unfilled_slots), 8)
        self.selections = []
        empty = await self.generate(kind='three_days')
        self.assertEqual(empty.saved.status, 'not_found')
        self.assertEqual(len(empty.saved.unfilled_slots), 9)
        self.assertEqual(empty.raw_agent['formatted'], {'selections': []})

    async def test_portions_include_child_and_exclude_infant_but_real_count_includes_both(self):
        self.db.add_all([FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=2),
                         FamilyMember(household_id=self.household_id, age_group='infant', sort_order=3)])
        self.db.commit()
        stocks = self.stock_for('R019')
        result = await self.generate()
        dish = result.calculations[0].dishes[0]
        self.assertEqual(dish.target_portions, Decimal('1.8'))
        self.assertEqual(next(i for i in dish.ingredients if i.unit_code == 'piece').required_amount, Decimal('1.8'))
        self.assertEqual(result.water[0].reference_ml, Decimal('27000'))
        self.assertEqual(result.domain_status, 'verified')
        expected = {str(stock.id): (2 if self.db.get(Unit, stock.unit_id).code == 'piece' else 1) for stock in stocks}
        self.assertEqual({use.stock_id: use.quantity for use in result.saved.items[0].stock_uses}, expected)
        self.assertTrue(all(use.calculation_status == 'verified' for use in result.saved.items[0].stock_uses))

    async def test_only_disliking_adult_gets_alternative_infant_does_not(self):
        other = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2)
        infant = FamilyMember(household_id=self.household_id, age_group='infant', sort_order=3)
        self.db.add_all([other, infant])
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=other.id, kind='flavor', name='カレー', tag_code='curry'))
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()
        self.selections = [self.selection('R003', alternatives=[{'recipe_id': str(self.recipe_ids['R013'])}])]
        result = await self.generate()
        self.assertEqual([d.target_portions for d in result.calculations[0].dishes], [Decimal('1'), Decimal('1')])
        self.assertEqual(result.saved.items[0].alternatives[0].member_ids, (str(other.id),))
        self.selections[0]['alternatives'][0]['member_refs'] = ['m3']
        from services.mastra_client import MastraResponseError
        with self.assertRaises(MastraResponseError):
            await self.generate()

    async def test_duplicate_choices_are_grouped_but_missing_alternatives_are_rejected(self):
        other = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2)
        self.db.add(other)
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=other.id, kind='flavor', name='カレー', tag_code='curry'))
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()
        alternative_id = str(self.recipe_ids['R013'])

        self.selections = [self.selection('R003', alternatives=[{'recipe_id': alternative_id}] * 2)]
        original = deepcopy(self.selections)
        accepted = await self.generate()
        self.assertEqual(len(accepted.saved.items[0].alternatives), 1)
        self.assertEqual(accepted.saved.items[0].alternatives[0].member_ids, (str(other.id),))
        self.assertEqual(accepted.raw_agent['formatted']['selections'], original)
        self.selections = [self.selection('R003')]
        invalid, _ = await self.generate_with_diagnostic('MISSING_INDIVIDUAL_ALTERNATIVE', 'recipient_missing')
        self.assertEqual(invalid.domain_status, 'validation_failed')
        self.assertIsNone(invalid.saved)

    async def test_infant_dislike_alone_does_not_authorize_an_alternative(self):
        infant = FamilyMember(household_id=self.household_id, age_group='infant', sort_order=2)
        self.db.add(infant)
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=infant.id, kind='flavor', name='カレー', tag_code='curry'))
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()
        self.selections = [self.selection('R003', alternatives=[
            {'recipe_id': str(self.recipe_ids['R013'])},
        ])]

        result, _ = await self.generate_with_diagnostic(
            'ALTERNATIVE_RECIPIENT_MISMATCH', 'recipient_excess',
        )

        self.assertEqual(result.domain_status, 'validation_failed')
        self.assertIsNone(result.saved)

    async def test_only_infant_recipients_are_rejected_for_nonempty_proposal(self):
        self.db.delete(self.adult)
        infant = FamilyMember(household_id=self.household_id, age_group='infant', sort_order=1)
        self.db.add(infant)
        self.db.commit()
        self.stock_for('R019')
        self.selections = [self.selection('R019')]

        result, _ = await self.generate_with_diagnostic(
            'NO_NORMAL_MEAL_RECIPIENTS', 'no_positive_portion_recipients',
        )

        self.assertEqual(result.domain_status, 'validation_failed')
        self.assertIsNone(result.saved)

    async def test_main_with_no_eaters_is_rejected_after_all_recipients_are_alternated(self):
        self.db.add(MemberDislike(family_member_id=self.adult.id, kind='flavor', name='カレー', tag_code='curry'))
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()
        self.selections = [self.selection('R003', alternatives=[
            {'recipe_id': str(self.recipe_ids['R013'])},
        ])]

        from services.mastra_client import MastraResponseError
        # The search now excludes this main first. Forcing it remains invalid;
        # the direct adoption guard is also covered by test_meal_alternatives.
        with self.assertRaises(MastraResponseError):
            await self.generate()

    async def test_mismatched_relation_main_is_excluded_and_cannot_be_forced(self):
        other = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2)
        self.db.add(other)
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=other.id, kind='flavor', name='カレー', tag_code='curry'))
        relation = self.db.get(
            RecipeAlternative, (self.recipe_ids['R003'], self.recipe_ids['R013']),
        )
        self.assertIsNotNone(relation)
        original_code = relation.dislike_tag_code
        different_code = self.db.scalar(
            select(FoodTag.code).where(FoodTag.code != 'curry').order_by(FoodTag.code),
        )
        self.assertIsNotNone(different_code)
        relation.dislike_tag_code = different_code
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()

        from services.mastra_client import MastraResponseError
        try:
            for alternatives in ([], [{'recipe_id': str(self.recipe_ids['R013'])}]):
                self.selections = [self.selection('R003', alternatives=alternatives)]
                with self.subTest(alternatives=bool(alternatives)), self.assertRaises(MastraResponseError):
                    await self.generate()
                self.assertNotIn(str(self.recipe_ids['R003']), self.calls[-1][1].candidate_ids)
            # Choose another appropriate registered dish instead of deleting a
            # necessary alternative from the incompatible main.
            self.stock_for('R019')
            self.selections = [self.selection('R019')]
            accepted = await self.generate()
            self.assertEqual(accepted.domain_status, 'verified')
            self.assertIsNotNone(accepted.saved)
        finally:
            relation.dislike_tag_code = original_code
            self.db.commit()

    async def test_free_text_dislike_returns_existing_pending_diagnostic(self):
        self.db.add(MemberDislike(
            family_member_id=self.adult.id, kind='ingredient', name='セロリ', tag_code=None,
        ))
        self.db.commit()
        self.stock_for('R019')
        self.selections = [self.selection('R019')]

        result, _ = await self.generate_with_diagnostic(
            'FREE_TEXT_DISLIKE_MATCHING_PENDING', 'free_text_dislike_pending',
        )

        self.assertEqual(result.domain_status, 'calculation_unknown')
        self.assertIsNone(result.saved)

    async def test_alternative_with_disliked_tag_has_safe_diagnostic(self):
        other = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2)
        self.db.add(other)
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=other.id, kind='flavor', name='カレー', tag_code='curry'))
        alternative_tag = self.db.get(RecipeTag, (self.recipe_ids['R013'], 'curry'))
        if alternative_tag is None:
            self.db.add(RecipeTag(recipe_id=self.recipe_ids['R013'], tag_code='curry'))
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()
        self.selections = [self.selection('R003', alternatives=[
            {'recipe_id': str(self.recipe_ids['R013'])},
        ])]

        from services.mastra_client import MastraResponseError
        try:
            with self.assertRaises(MastraResponseError):
                await self.generate()
            self.assertNotIn(str(self.recipe_ids['R003']), self.calls[-1][1].candidate_ids)
            # Direct adoption still reports ALTERNATIVE_DISLIKE_VIOLATION;
            # covered independently of the earlier search rejection.
        finally:
            if alternative_tag is None:
                self.db.delete(self.db.get(RecipeTag, (self.recipe_ids['R013'], 'curry')))
                self.db.commit()

    async def test_recipient_diagnostic_log_excludes_ai_and_family_data(self):
        other = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2)
        self.db.add(other)
        self.db.flush()
        self.db.add(MemberDislike(
            family_member_id=other.id, kind='flavor', name='PRIVATE_DISLIKE_NAME', tag_code='milk',
        ))
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()
        self.selections = [self.selection('R003', alternatives=[
            {'recipe_id': str(self.recipe_ids['R013'])},
        ])]
        self.selections[0]['reason'] = 'PRIVATE_AI_RESPONSE_MARKER'

        result, message = await self.generate_with_diagnostic(
            'ALTERNATIVE_RECIPIENT_MISMATCH', 'recipient_excess',
        )

        request_id_pattern = r'[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}'
        message_without_request_id = re.sub(request_id_pattern, '<request_id>', message, flags=re.I)
        for private_value in (
            self.uid,
            str(self.household_id),
            str(self.recipe_ids['R003']),
            str(self.recipe_ids['R013']),
            'curry',
            'm1',
            'm2',
            'PRIVATE_DISLIKE_NAME',
            'PRIVATE_AI_RESPONSE_MARKER',
        ):
            with self.subTest(private_value=private_value):
                self.assertNotIn(private_value, message_without_request_id)
        self.assertRegex(message, rf'request_id={request_id_pattern}')
        self.assertIsNotNone(result.request_id)
        self.assertRegex(result.request_id, r'^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')

    async def test_diagnostic_sink_failure_preserves_502_and_reservation_cleanup(self):
        from services.mastra_client import MastraHttpClient
        from services.meal_suggestions_service import MealSuggestionsService

        other = FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2)
        self.db.add(other)
        self.db.flush()
        self.db.add(MemberDislike(family_member_id=other.id, kind='flavor', name='カレー', tag_code='milk'))
        self.db.commit()
        self.stock_for('R003', 'R013')
        self.water_stock()
        self.selections = [self.selection('R003', alternatives=[
            {'recipe_id': str(self.recipe_ids['R013'])},
        ])]

        reservation = mock.AsyncMock()
        service = MealSuggestionsService(integration=self.service)
        async def respond(_client, payload, *, headers, deadline):
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            return output(deepcopy(self.selections))

        with (mock.patch.object(MastraHttpClient, 'post_json_async', respond),
              mock.patch.object(service, '_require_family'),
              mock.patch('services.meal_suggestions_service.MealUsageReservation', return_value=reservation),
              mock.patch('services.meal_proposal_integration.logger.warning',
                         side_effect=RuntimeError('synthetic diagnostic sink failure')),
              self.assertRaises(ApiException) as caught):
            await service.generate(self.user)

        self.assertEqual((caught.exception.status_code, caught.exception.code), (502, 'AI_OUTPUT_INVALID'))
        self.assertNotIn('synthetic diagnostic sink failure', caught.exception.message)
        reservation.reserve.assert_awaited_once()
        reservation.cleanup.assert_awaited_once()

    async def test_condition_failures_have_domain_metadata_without_recipient_warning(self):
        from types import SimpleNamespace
        from services.meal_proposal_integration import _eligible
        self.stock_for('R019')
        for mode, minutes, fire, water, code in (
            ('normal', 31, False, False, 'COOKING_TIME_VIOLATION'),
            ('no_fire', 10, True, False, 'EQUIPMENT_CONDITION_VIOLATION'),
            ('no_cooking_water', 10, False, True, 'COOKING_WATER_CONDITION_VIOLATION'),
        ):
            recipe = SimpleNamespace(uses_fire=fire, uses_microwave=False,
                                     uses_cooking_water=water, cooking_water_ml=int(water), cook_minutes=minutes)
            def invalid_recipe(selections, payload, ledger):
                _eligible(recipe, dict(payload, mode=mode, cooking_time_minutes=30))
            with (self.subTest(code=code),
                  mock.patch('services.meal_proposal_integration._requests', side_effect=invalid_recipe)):
                result = await self.generate()
            self.assertEqual((result.failure_stage, result.failure_code), ('domain_validation', code))
            self.assertFalse(result.diagnostic_logged)
            self.assertIsNone(result.saved)

    async def test_representation_errors_keep_the_actual_failure_boundary(self):
        from pydantic import ValidationError
        invalid = ValidationError.from_exception_data('Synthetic', [
            {'type': 'int_parsing', 'loc': ('value',), 'input': 'PRIVATE_VALIDATION_INPUT'},
        ])
        self.stock_for('R019')
        for target, stage, code in (
            ('calculate_today', 'calculation', 'CALCULATION_FAILED'),
            ('_persistence_data', 'persistence_validation', 'PERSISTENCE_REPRESENTATION_INVALID'),
            ('MealProposalStore.replace_latest', 'persistence', 'PERSISTENCE_VALIDATION_FAILED'),
        ):
            with (self.subTest(stage=stage),
                  mock.patch('services.meal_proposal_integration.' + target, side_effect=invalid)):
                result = await self.generate()
            self.assertEqual((result.failure_stage, result.failure_code), (stage, code))
            self.assertIsNone(result.saved)
        result = await self.generate(result_builder=mock.Mock(side_effect=invalid))
        self.assertEqual((result.failure_stage, result.failure_code), ('public_projection', 'PUBLIC_PROJECTION_FAILED'))
        self.assertIsNone(result.saved)
        with Session(self.engine) as db:
            self.assertIsNone(MealProposalStore(db, self.household_id).get_latest(kind='today', mode='normal'))

    async def test_unnecessary_alternative_is_rejected_without_deleting_it_from_raw(self):
        self.stock_for('R057', 'R051')
        self.selections = [self.selection('R057', alternatives=[{'recipe_id': str(self.recipe_ids['R051'])}])]
        result = await self.generate()
        self.assertEqual(result.domain_status, 'validation_failed')
        self.assertEqual(result.raw_agent['formatted']['selections'], self.selections)
        self.assertIsNone(result.saved)

    async def test_registered_unknown_ingredient_is_never_filled_from_stock(self):
        self.stock_for('R057')
        self.selections = [self.selection('R057')]
        result = await self.generate()
        self.assertEqual(result.domain_status, 'verified')
        unknown = result.calculations[0].dishes[0].ingredients[-1]
        self.assertIsNone(unknown.required_amount)
        self.assertIsNone(unknown.allocated_amount)
        self.assertIsNotNone(result.saved)
        self.assertTrue(any(use.quantity is None for use in result.saved.items[0].stock_uses))

    async def test_inventory_change_during_generation_is_not_adopted(self):
        stocks = self.stock_for('R019')

        def change():
            with Session(self.engine) as db, db.begin():
                row = db.get(StockItem, stocks[0].id)
                row.quantity = 1
                row.version += 1

        result = await self.generate(before_response=change)
        self.assertEqual(result.domain_status, 'validation_failed')
        self.assertIn('INPUT_CHANGED', result.diagnostics)
        self.assertIsNone(result.saved)

    async def test_water_reference_includes_cooking_and_unknown_capacity_is_not_zero(self):
        self.stock_for('R003')
        self.water_stock()
        self.selections = [self.selection('R003', day=1, meal='lunch')]
        result = await self.generate(kind='three_days')
        water = result.water[0]
        self.assertEqual((water.reference_ml, water.stock_ml, water.cooking_water_ml),
                         (Decimal('9000'), Decimal('20000'), Decimal('170')))
        self.assertEqual(water.reference_shortage_ml, Decimal('0'))
        self.assertEqual(result.saved.cooking_water_ml, 170)
        self.water_stock(None)
        unknown = await self.generate(kind='three_days')
        self.assertEqual(unknown.domain_status, 'verified')
        self.assertIsNone(unknown.water[0].stock_ml)
        self.assertIsNone(unknown.water[0].cooking_shortage_ml)
        self.assertIsNotNone(unknown.saved)
        self.assertEqual(self.service.get_latest(self.user, kind='three_days', mode='normal').plan_id,
                         unknown.saved.plan_id)

    async def test_known_water_shortage_is_not_an_ai_error_or_hidden_as_zero(self):
        self.stock_for('R003')
        water = self.water_stock(Decimal('1'))
        self.selections = [self.selection('R003')]
        result = await self.generate()
        self.assertEqual(result.domain_status, 'verified')
        self.assertEqual(result.water[0].cooking_shortage_ml, Decimal('160'))
        self.assertIsNotNone(result.saved)
        self.db.refresh(water)
        self.assertEqual(water.quantity, 10)

    async def test_zero_empty_unknown_subcategory_and_expired_stock_do_not_fund_meals(self):
        stocks = self.stock_for('R019')
        rice, meat = stocks
        rice.quantity = 0
        rice.expires_on, rice.expiry_precision, rice.expiry_type = null(), null(), null()
        meat.quantity_type, meat.quantity, meat.unit_id, meat.remaining_level = 'bulk', None, None, 'empty'
        self.db.commit()
        self.selections = []
        empty = await self.generate()
        self.assertEqual(empty.saved.status, 'not_found')
        self.assertEqual(self.calls[-1][0]['stocks'], [])
        self.db.refresh(rice)
        today = datetime.now(ZoneInfo('Asia/Tokyo')).date()
        rice.quantity, rice.expires_on, rice.expiry_precision, rice.expiry_type = 9, today, 'day', 'use_by'
        self.db.commit()
        await self.generate()
        self.assertEqual(len(self.calls[-1][0]['stocks']), 1)  # expiration day is usable
        rice.expires_on = today - timedelta(days=1)
        self.db.commit()
        await self.generate()
        self.assertEqual(self.calls[-1][0]['stocks'], [])
        rice.expires_on, rice.subcategory_id = date(2090, 1, 1), None
        self.db.commit()
        await self.generate()
        self.assertEqual(self.calls[-1][0]['stocks'], [])

    async def test_unconverted_bulk_and_estimated_expiry_remain_unresolved(self):
        stocks = self.stock_for('R019')
        row = stocks[-1]
        row.quantity_type, row.quantity, row.unit_id, row.remaining_level = 'bulk', None, None, 'full'
        self.db.commit()
        result = await self.generate()
        self.assertEqual(result.domain_status, 'verified')
        ingredient = result.calculations[0].dishes[0].ingredients[-1]
        self.assertIsNone(ingredient.shortage_amount)
        self.assertIn('BULK_AMOUNT_UNKNOWN', [i.reason for i in ingredient.issues])
        self.assertTrue(any(use.quantity is None for use in result.saved.items[0].stock_uses))
        unit_id = self.db.scalar(select(Unit.id).where(Unit.code == 'can'))
        row.quantity_type, row.quantity, row.remaining_level, row.unit_id = 'count', 9, None, unit_id
        row.expiry_type = 'estimated'
        self.db.commit()
        result = await self.generate()
        self.assertEqual((result.failure_stage, result.failure_code), ('calculation', 'CALCULATION_POLICY_PENDING'))
        self.assertIn('ESTIMATED_EXPIRY_POLICY_PENDING',
                      [i.reason for i in result.calculations[0].dishes[0].ingredients[-1].issues])
        self.assertIsNone(result.saved)

    async def test_household_scope_is_resolved_from_auth_and_latest_is_not_shared(self):
        self.stock_for('R019')
        saved = await self.generate()
        other_uid = 'integration-other-' + uuid4().hex
        other, _ = SqlAccountRepository(self.db).create_if_absent(other_uid, None)
        try:
            self.assertEqual(self.service.get_latest(self.user, kind='today', mode='normal'), saved.saved)
            self.assertIsNone(self.service.get_latest(CurrentUser(other_uid, None), kind='today', mode='normal'))
            self.assertIsNone(MealProposalStore(self.db, other.household_id).get_plan(saved.saved.plan_id))
            with self.assertRaises(TypeError):
                self.service.get_latest({'uid': self.uid}, kind='today', mode='normal')
        finally:
            self.db.rollback()
            self.db.execute(delete(Household).where(Household.id == other.household_id))
            self.db.commit()

    async def test_disabled_does_not_open_sessions_or_contact_mastra(self):
        with mock.patch.dict(os.environ, {'MEAL_AGENT_ENABLED': '0'}), \
                mock.patch.object(self.service, 'session_factory') as factory:
            with self.assertRaises(ApiException) as caught:
                await self.service.generate(self.user, kind='today', mode='normal')
            self.assertEqual(caught.exception.code, 'MEAL_AGENT_DISABLED')
            factory.assert_not_called()

    async def test_cancel_or_deadline_after_flush_rolls_back_replacement(self):
        self.stock_for('R019')
        old = await self.generate()
        original = self.service._integrate
        replace = MealProposalStore.replace_latest
        deadline = None

        def process(*args, **kwargs):
            nonlocal deadline
            deadline = args[-1]
            return original(*args, **kwargs)

        for expired in (False, True):
            def interrupt(store, data):
                result = replace(store, data)
                if expired:
                    deadline.ends_at = deadline._clock()
                else:
                    deadline.cancel()
                return result

            with self.subTest(expired=expired), mock.patch.object(self.service, '_integrate', process), \
                    mock.patch.object(MealProposalStore, 'replace_latest', interrupt), \
                    self.assertRaises((MealWorkCancelled, TimeoutError)):
                await self.generate()
            self.assertEqual(self.service.get_latest(self.user, kind='today', mode='normal'), old.saved)

    async def test_commit_error_is_safe_and_preserves_previous_proposal(self):
        self.stock_for('R019')
        old = await self.generate()
        private = 'synthetic-private-sql-parameter'
        error = OperationalError('SELECT private', {'name': private}, Exception(private))
        with mock.patch.object(Session, 'commit', side_effect=error), self.assertRaises(ApiException) as caught:
            await self.generate()
        self.assertEqual(caught.exception.code, 'INTERNAL_SERVER_ERROR')
        self.assertNotIn(private, caught.exception.message)
        self.assertEqual(self.service.get_latest(self.user, kind='today', mode='normal'), old.saved)
