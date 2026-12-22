"""Disposable PostgreSQL + real internal integration; only AI/auth/quota are mocked.

The usage runner below is a TEST DOUBLE, not a production reservation policy.
"""

from datetime import datetime, timezone
from decimal import Decimal
import os
import unittest
from unittest import mock

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import CookLog, FamilyMember, Household, MealPlan, RecipeIngredient, StockItem, Unit
from tests import test_meal_proposal_integration_db as fixtures
from services.meal_proposal_storage import MealProposalStore
from schemas.cook_completion import CookCompleteRequest
from services.cook_completion_service import CookCompletionService


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable TEST_DATABASE_URL')
class TodayPublicDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.MealProposalIntegrationDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.MealProposalIntegrationDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.MealProposalIntegrationDatabaseTests.asyncTearDown
    selection = fixtures.MealProposalIntegrationDatabaseTests.selection
    stock_for = fixtures.MealProposalIntegrationDatabaseTests.stock_for
    water_stock = fixtures.MealProposalIntegrationDatabaseTests.water_stock
    generate_internal = fixtures.MealProposalIntegrationDatabaseTests.generate

    async def asyncSetUp(self):
        await fixtures.MealProposalIntegrationDatabaseTests.asyncSetUp(self)
        self.db.get(Household, self.household_id).cooking_time_minutes = 30
        self.db.commit()
        from services.meal_suggestions_service import MealSuggestionsService

        async def mock_usage_runner(user, operation):
            return await operation()  # Explicit test-only quota bypass.

        self.public_service = MealSuggestionsService(integration=self.service, usage_runner=mock_usage_runner)

    async def public(self, max_results=3):
        from core.meal_context import verify_context
        from services.mastra_client import MastraHttpClient
        from services.meal_agent_scope import scoped_search
        from tests.test_meal_agent import ENV, output

        async def respond(client, payload, *, headers, deadline):
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            return output(self.selections)

        with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
            return await self.public_service.generate(self.user, max_results=max_results)

    async def test_public_mapping_and_maximum_keep_actual_snapshot_ids(self):
        self.stock_for('R019', quantity=1)
        self.selections *= 3
        response = await self.public(1)
        self.assertEqual(response.status, 'success')
        self.assertEqual(len(response.suggestions), 1)
        item = response.suggestions[0]
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_latest(kind='today', mode='normal')
            self.assertEqual(len(saved.items), 1)
            self.assertEqual(item.suggestion_id, saved.items[0].suggestion_id)
            self.assertEqual(item.stock_uses[0].stock_version, 1)
            self.assertTrue(all(db.get(StockItem, int(u.stock_id)).quantity == 1 for u in item.stock_uses))
        self.assertEqual(len(self.selections), 3)  # Preserve the source response.

    async def test_main_age_group_counts_use_proposal_time_family_and_ignore_infants(self):
        self.db.add_all([
            FamilyMember(household_id=self.household_id, age_group='adult', sort_order=2),
            FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=3),
            FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=4),
            FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=5),
            FamilyMember(household_id=self.household_id, age_group='infant', sort_order=6),
        ])
        self.db.commit()
        self.stock_for('R019')
        self.selections *= 2

        first = await self.public()
        self.assertEqual(first.status, 'success')
        self.assertEqual(first.member_count, 6)
        self.assertEqual(len(first.suggestions), 2)
        for meal in first.suggestions:
            self.assertEqual(meal.servings, Decimal('4.4'))
            self.assertEqual(meal.age_group_counts.model_dump(),
                             {'adult': 2, 'elementary': 2, 'preschool': 1})

        self.db.get(FamilyMember, self.adult.id).age_group = 'elementary'
        self.db.commit()
        second = await self.public()
        self.assertEqual(first.suggestions[0].age_group_counts.model_dump(),
                         {'adult': 2, 'elementary': 2, 'preschool': 1})
        self.assertEqual(second.suggestions[0].servings, Decimal('4.2'))
        self.assertEqual(second.suggestions[0].age_group_counts.model_dump(),
                         {'adult': 1, 'elementary': 3, 'preschool': 1})

    async def test_main_and_alternatives_partition_age_group_counts(self):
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
        self.selections = [self.selection('R003', alternatives=[
            {'recipe_id': alternative_id},
            {'recipe_id': alternative_id},
        ])]

        response = await self.public()
        self.assertEqual(response.status, 'success')
        self.assertEqual(response.member_count, 5)
        self.assertEqual(response.water.reference_required_ml, 45000)
        meal = response.suggestions[0]
        self.assertEqual(meal.servings, Decimal('1'))
        self.assertEqual(meal.age_group_counts.model_dump(), {'adult': 1, 'elementary': 0, 'preschool': 0})
        self.assertEqual([a.age_group_counts.model_dump() for a in meal.alternatives], [
            {'adult': 0, 'elementary': 2, 'preschool': 1},
        ])
        self.assertEqual([a.member_ids for a in meal.alternatives],
                         [[str(elementary_one.id), str(elementary_two.id), str(preschool.id)]])
        self.assertEqual([a.servings for a in meal.alternatives], [Decimal('2.4')])

    async def test_known_shortage_is_saved_with_additional_ingredients(self):
        stocks = self.stock_for('R019', quantity=1)
        self.db.add(FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=2))
        can_id = self.db.scalar(select(Unit.id).where(Unit.code == 'can'))
        can_stock = next(stock for stock in stocks if stock.unit_id == can_id)
        self.db.delete(can_stock)
        can_ingredient = self.db.scalar(select(RecipeIngredient).where(
            RecipeIngredient.recipe_id == self.recipe_ids['R019'], RecipeIngredient.unit_id == can_id))
        can_ingredient.amount = Decimal('0.60')
        self.db.commit()
        response = await self.public()
        self.assertEqual(response.status, 'success')
        additional = {item.name: item.quantity_text for item in response.suggestions[0].additional_ingredients}
        self.assertEqual(additional['パックご飯'], '1個')
        self.assertEqual(additional['肉の缶詰(焼き鳥・コンビーフなど)'], '2缶')
        self.assertEqual(len(response.suggestions[0].stock_uses), 1)
        saved = MealProposalStore(self.db, self.household_id).get_latest(kind='today', mode='normal')
        snapshot = {item.name: item.quantity_text for item in saved.items[0].calculation_snapshot.additional_ingredients}
        self.assertEqual(snapshot, additional)
        amounts = {item.name: item.missing_quantity for item in saved.items[0].calculation_snapshot.shortages}
        self.assertEqual(amounts['パックご飯'], Decimal('0.8'))
        self.assertEqual(amounts['肉の缶詰(焼き鳥・コンビーフなど)'], Decimal('1.08'))

    async def test_display_units_are_loaded_from_the_unit_master(self):
        from services.meal_display import format_shortage_quantity, load_unit_names

        codes = {'bag', 'can', 'piece', 'bottle', 'pack', 'box', 'meal', 'g', 'ml'}
        labels = load_unit_names(self.db, codes)

        self.assertEqual(labels, {
            'bag': '袋', 'can': '缶', 'piece': '個', 'bottle': '本', 'pack': 'パック',
            'box': '箱', 'meal': '食', 'g': 'g', 'ml': 'ml',
        })
        count_codes = codes - {'g', 'ml'}
        self.assertEqual(
            {code: format_shortage_quantity(Decimal('1.2'), code, labels) for code in count_codes},
            {code: f'2{labels[code]}' for code in count_codes})

    async def test_bulk_keeps_id_unknown_quantity_and_uses_existing_manual_completion(self):
        rows = self.stock_for('R019')
        bulk = rows[-1]
        bulk.quantity_type, bulk.quantity, bulk.unit_id, bulk.remaining_level = 'bulk', None, None, 'full'
        self.db.commit()
        response = await self.public()
        item = response.suggestions[0]
        use = next(u for u in item.stock_uses if u.stock_id == str(bulk.id))
        self.assertIsNone(use.quantity)
        self.assertEqual(use.calculation_status, 'unknown')
        self.assertTrue(any('量を確認し' in (i.quantity_text or '') for i in item.additional_ingredients))
        expected = [{'stock_id': u.stock_id, 'version': u.stock_version}
                    for u in item.stock_uses if u.quantity is not None or u.stock_id == str(bulk.id)]
        request = CookCompleteRequest.model_validate({
            'suggestion_id': item.suggestion_id, 'idempotency_key': 'public-bulk-test',
            'expected_stock_versions': expected,
            'bulk_remaining_updates': [{'stock_id': str(bulk.id), 'remaining_level': 'half'}],
        })
        with Session(self.engine) as db:
            result = CookCompletionService(db).complete(self.household_id, int(item.recipe_id), request)
            self.assertEqual(result.status, 'completed')
            self.assertEqual(db.get(StockItem, bulk.id).remaining_level, 'half')

    async def test_unknown_registered_amount_remains_unknown_and_is_saved(self):
        self.stock_for('R057')
        self.selections = [self.selection('R057')]
        response = await self.public()
        self.assertTrue(response.suggestions[0].additional_ingredients)
        self.assertTrue(any(u.quantity is None for u in response.suggestions[0].stock_uses))

    async def test_not_found_keeps_known_water_subtotal_and_unknown_is_not_zero(self):
        self.selections = []
        self.water_stock()
        self.water_stock(None)
        response = await self.public()
        self.assertEqual(response.status, 'not_found')
        self.assertEqual(response.suggestions, [])
        self.assertIsNone(response.water.stock_available_ml)
        self.assertIsNone(response.water.shortage_ml)
        self.assertEqual(response.water.stock_known_ml, 20000)
        self.assertEqual(response.water.calculation_status, 'partial')

    async def test_family_not_configured_stops_before_agent(self):
        from core.errors import ApiException
        self.db.get(Household, self.household_id).cooking_time_minutes = None
        self.db.commit()
        with mock.patch.object(self.service, 'generate', wraps=self.service.generate) as generate:
            with self.assertRaises(ApiException) as caught:
                await self.public()
            self.assertEqual(caught.exception.code, 'FAMILY_NOT_CONFIGURED')
            generate.assert_not_called()

    async def test_response_validation_failure_rolls_back_and_keeps_previous(self):
        self.stock_for('R019')
        old = await self.public()
        with mock.patch('services.meal_suggestions_service.build_today_response', side_effect=ValueError('synthetic')):
            with self.assertRaises(Exception):
                await self.public()
        latest = self.service.get_latest(self.user, kind='today', mode='normal')
        self.assertEqual(latest.items[0].suggestion_id, old.suggestions[0].suggestion_id)

    async def test_new_proposal_expires_cooked_history_without_fixed_ttl(self):
        self.stock_for('R019')
        first = await self.public()
        item = first.suggestions[0]
        self.db.add(CookLog(household_id=self.household_id, meal_plan_item_id=int(item.suggestion_id),
                            suggestion_id=int(item.suggestion_id), recipe_id=int(item.recipe_id),
                            servings=item.servings, idempotency_key='keep-public-history', request_hash='a'*64))
        self.db.commit()
        old = self.service.get_latest(self.user, kind='today', mode='normal')
        self.assertIsNone(old.expires_at)
        second = await self.public()
        with Session(self.engine) as db:
            retained = db.get(MealPlan, int(old.plan_id))
            self.assertIsNotNone(retained)
            self.assertLessEqual(retained.expires_at, datetime.now(timezone.utc))
            newest = MealProposalStore(db, self.household_id).get_suggestion(second.suggestions[0].suggestion_id)
            self.assertIsNotNone(newest)

    async def test_public_http_to_real_db_and_json_number_date_types(self):
        import importlib
        from fastapi.testclient import TestClient
        from core import auth
        from routers import meal_suggestions
        from services.mastra_client import MastraHttpClient
        from services.meal_agent_scope import scoped_search
        from core.meal_context import verify_context
        from tests.test_meal_agent import ENV, output
        self.stock_for('R019')
        async def respond(client, payload, *, headers, deadline):
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            return output(self.selections)
        main = importlib.import_module('main')
        with mock.patch.dict(main.app.dependency_overrides, {
            meal_suggestions.get_meal_suggestions_service: lambda: self.public_service,
        }), mock.patch.object(auth, 'verify_token', return_value={'uid': self.uid}), \
                mock.patch.object(MastraHttpClient, 'post_json_async', respond), \
                TestClient(main.app, raise_server_exceptions=False) as client:
            response = client.post('/v1/meal-suggestions', json={}, headers={'Authorization': 'Bearer synthetic'})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsInstance(body['suggestions'][0]['servings'], (int, float))
        self.assertEqual(body['suggestions'][0]['stock_uses'][0]['expires_on'], '2090-01-01')
        self.assertNotIn(self.uid, response.text)
        self.assertNotIn('raw_agent', body)

    async def test_other_household_gets_only_its_own_stock_ids(self):
        from uuid import uuid4
        from core.auth import CurrentUser
        from services.account_repository import SqlAccountRepository
        from models import FamilyMember
        rows = self.stock_for('R019')
        first = await self.public()
        uid = 'public-other-' + uuid4().hex
        account, _ = SqlAccountRepository(self.db).create_if_absent(uid, None)
        self.db.get(Household, account.household_id).cooking_time_minutes = 30
        self.db.add(FamilyMember(household_id=account.household_id, age_group='adult'))
        ids = []
        for row in rows:
            other = StockItem(household_id=account.household_id, name='他家庭の合成在庫', category_id=row.category_id,
                              subcategory_id=row.subcategory_id, quantity_type='count', quantity=9,
                              unit_id=row.unit_id, expires_on=row.expires_on, expiry_precision='day', expiry_type='best_before')
            self.db.add(other)
            self.db.flush()
            ids.append(str(other.id))
        self.db.commit()
        original = self.user
        try:
            self.user = CurrentUser(uid, None)
            response = await self.public()
            self.assertEqual({u.stock_id for u in response.suggestions[0].stock_uses}, set(ids))
            with Session(self.engine) as db:
                store = MealProposalStore(db, account.household_id)
                self.assertIsNone(store.get_suggestion(first.suggestions[0].suggestion_id))
        finally:
            from sqlalchemy import delete
            self.user = original
            self.db.rollback()
            self.db.execute(delete(Household).where(Household.id == account.household_id))
            self.db.commit()

    async def test_missing_account_is_404_and_does_not_call_agent(self):
        from core.auth import CurrentUser
        from core.errors import ApiException
        with mock.patch.object(self.service, 'generate') as generate:
            with self.assertRaises(ApiException) as caught:
                await self.public_service.generate(CurrentUser('nonexistent-synthetic-user', None))
            self.assertEqual((caught.exception.status_code, caught.exception.code), (404, 'ACCOUNT_NOT_INITIALIZED'))
            generate.assert_not_called()

    async def test_changed_stock_version_is_rejected_by_existing_completion(self):
        from core.errors import ApiException
        self.stock_for('R019')
        response = await self.public()
        item = response.suggestions[0]
        with Session(self.engine) as db, db.begin():
            row = db.get(StockItem, int(item.stock_uses[0].stock_id))
            row.quantity = 7
            row.version += 1
        request = CookCompleteRequest.model_validate({
            'suggestion_id': item.suggestion_id, 'idempotency_key': 'public-stale',
            'expected_stock_versions': [{'stock_id': u.stock_id, 'version': u.stock_version} for u in item.stock_uses],
            'bulk_remaining_updates': [],
        })
        with Session(self.engine) as db, self.assertRaises(ApiException) as caught:
            CookCompletionService(db).complete(self.household_id, int(item.recipe_id), request)
        self.assertEqual(caught.exception.code, 'STOCK_CONFLICT')
        with Session(self.engine) as db:
            self.assertEqual(db.get(StockItem, int(item.stock_uses[0].stock_id)).quantity, 7)

    async def test_committed_completion_replay_survives_new_proposal_expiry(self):
        self.stock_for('R019')
        first = await self.public()
        item = first.suggestions[0]
        request = CookCompleteRequest.model_validate({
            'suggestion_id': item.suggestion_id, 'idempotency_key': 'public-replay',
            'expected_stock_versions': [{'stock_id': u.stock_id, 'version': u.stock_version} for u in item.stock_uses],
            'bulk_remaining_updates': [],
        })
        with Session(self.engine) as db:
            original = CookCompletionService(db).complete(self.household_id, int(item.recipe_id), request)
        await self.public()
        with Session(self.engine) as db:
            replay = CookCompletionService(db).complete(self.household_id, int(item.recipe_id), request)
            self.assertEqual(replay, original)

    def family_request(self, *, minutes=20):
        from schemas.family import FamilyPutRequest
        return FamilyPutRequest.model_validate({
            'cooking_time_minutes': minutes,
            'members': [{'member_id': str(self.adult.id), 'nickname': None, 'age_group': 'adult', 'dislikes': []}],
        })

    async def test_family_change_expires_all_kinds_modes_only_in_its_household(self):
        from sqlalchemy import delete
        from services.family_service import FamilyService
        self.stock_for('R019')
        await self.public()
        other = Household()
        self.db.add(other)
        self.db.flush()
        extra = [MealPlan(household_id=hid, kind=kind, mode=mode, status='not_found')
                 for hid, kind, mode in [(self.household_id, 'three_days', 'no_fire'),
                                         (self.household_id, 'today', 'no_cooking_water'),
                                         (other.id, 'today', 'normal')]]
        self.db.add_all(extra)
        self.db.commit()
        try:
            with Session(self.engine) as db:
                result = FamilyService(db).put_family(self.household_id, self.family_request())
                self.assertEqual(result.cooking_time_minutes, 20)
            with Session(self.engine) as db:
                from sqlalchemy import select
                own = list(db.scalars(select(MealPlan).where(MealPlan.household_id == self.household_id)))
                self.assertTrue(all(p.expires_at is not None and p.expires_at <= datetime.now(timezone.utc) for p in own))
                self.assertIsNone(db.get(MealPlan, extra[-1].id).expires_at)
        finally:
            self.db.rollback()
            self.db.execute(delete(Household).where(Household.id == other.id))
            self.db.commit()

    async def test_family_change_blocks_new_completion_but_keeps_committed_replay(self):
        from core.errors import ApiException
        from services.family_service import FamilyService
        self.stock_for('R019')
        self.selections *= 2
        response = await self.public()
        item = response.suggestions[0]
        request = CookCompleteRequest.model_validate({
            'suggestion_id': item.suggestion_id, 'idempotency_key': 'family-replay',
            'expected_stock_versions': [{'stock_id': u.stock_id, 'version': u.stock_version} for u in item.stock_uses],
            'bulk_remaining_updates': [],
        })
        with Session(self.engine) as db:
            first = CookCompletionService(db).complete(self.household_id, int(item.recipe_id), request)
        with Session(self.engine) as db:
            FamilyService(db).put_family(self.household_id, self.family_request())
        with Session(self.engine) as db:
            self.assertEqual(CookCompletionService(db).complete(self.household_id, int(item.recipe_id), request), first)
        new_request = request.model_copy(update={'idempotency_key': 'family-new-click'})
        with Session(self.engine) as db, self.assertRaises(ApiException) as caught:
            CookCompletionService(db).complete(self.household_id, int(item.recipe_id), new_request)
        self.assertEqual(caught.exception.code, 'SUGGESTION_ALREADY_COOKED')
        unused = request.model_copy(update={'suggestion_id': response.suggestions[1].suggestion_id,
                                            'idempotency_key': 'family-unused'})
        with Session(self.engine) as db:
            with self.assertRaises(ApiException) as caught:
                CookCompletionService(db).complete(self.household_id, int(item.recipe_id), unused)
            self.assertEqual(caught.exception.code, 'SUGGESTION_EXPIRED')

    async def test_family_and_expiry_roll_back_together_on_invalidation_failure(self):
        from sqlalchemy.sql.dml import Update
        from services.family_service import FamilyService
        self.stock_for('R019')
        before = await self.public()
        execute = Session.execute
        def fail_expiry(db, statement, *args, **kwargs):
            if isinstance(statement, Update) and statement.table.name == 'meal_plans':
                raise RuntimeError('synthetic-invalidation-failure')
            return execute(db, statement, *args, **kwargs)
        with mock.patch.object(Session, 'execute', fail_expiry), Session(self.engine) as db:
            with self.assertRaises(RuntimeError):
                FamilyService(db).put_family(self.household_id, self.family_request())
        with Session(self.engine) as db:
            self.assertEqual(db.get(Household, self.household_id).cooking_time_minutes, 30)
            self.assertIsNone(MealProposalStore(db, self.household_id).get_latest(kind='today', mode='normal').expires_at)
            self.assertIsNotNone(MealProposalStore(db, self.household_id).get_suggestion(before.suggestions[0].suggestion_id))

    async def test_identical_family_put_does_not_invalidate(self):
        from services.family_service import FamilyService
        self.stock_for('R019')
        await self.public()
        with Session(self.engine) as db:
            FamilyService(db).put_family(self.household_id, self.family_request(minutes=30))
        self.assertIsNone(self.service.get_latest(self.user, kind='today', mode='normal').expires_at)

    async def test_unknown_count_is_not_deducted_and_can_be_manually_updated_via_stock_api(self):
        import importlib
        from fastapi.testclient import TestClient
        from core import auth
        from routers import stocks
        self.stock_for('R057', quantity=9)
        self.selections = [self.selection('R057')]
        response = await self.public()
        item = response.suggestions[0]
        unknown = [use for use in item.stock_uses if use.quantity is None]
        self.assertTrue(unknown)
        with Session(self.engine) as db:
            before = {use.stock_id: (db.get(StockItem, int(use.stock_id)).quantity,
                                    db.get(StockItem, int(use.stock_id)).version) for use in unknown}
        request = CookCompleteRequest.model_validate({
            'suggestion_id': item.suggestion_id, 'idempotency_key': 'unknown-manual-update',
            'expected_stock_versions': [{'stock_id': use.stock_id, 'version': use.stock_version}
                                        for use in item.stock_uses if use.quantity is not None],
            'bulk_remaining_updates': [],
        })
        with Session(self.engine) as db:
            completion = CookCompletionService(db).complete(self.household_id, int(item.recipe_id), request)
            for use in unknown:
                row = db.get(StockItem, int(use.stock_id))
                self.assertEqual((row.quantity, row.version), before[use.stock_id])
                shortage = next(s for s in completion.shortages if s.stock_id == use.stock_id)
                self.assertEqual(shortage.reason_code, 'CALCULATION_UNKNOWN')
                self.assertIsNone(shortage.requested_quantity)
                self.assertIsNone(shortage.actually_deducted_quantity)
                self.assertIsNone(shortage.shortage_quantity)
        target = unknown[0]
        def get_test_db():
            with Session(self.engine) as db:
                yield db
        main = importlib.import_module('main')
        with mock.patch.dict(main.app.dependency_overrides, {stocks.get_db: get_test_db}), \
                mock.patch.object(auth, 'verify_token', return_value={'uid': self.uid}), \
                TestClient(main.app, raise_server_exceptions=False) as client:
            updated = client.patch('/v1/stocks/' + target.stock_id,
                                   headers={'Authorization': 'Bearer synthetic'},
                                   json={'expected_version': target.stock_version, 'quantity': 8})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual((updated.json()['quantity'], updated.json()['version']), (8, target.stock_version + 1))
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_suggestion(item.suggestion_id)
            snapshot = next(use for use in saved.stock_uses if use.stock_id == target.stock_id)
            self.assertIsNone(snapshot.quantity)
            self.assertEqual(snapshot.stock_version, target.stock_version)
