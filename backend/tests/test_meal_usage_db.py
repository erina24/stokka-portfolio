"""Internal transaction seam only, NOT the shared usage_service contract.

The #151 self-committing shared provider uses a separate finalization path.
This suite retains the non-committing notification contract; real provider
coverage is in test_meal_usage_connection_db. No quota policy is faked here. A synchronous internal callback observes the proposal before its owning
transaction commits; real shared functions must not be connected until reviewed.
"""

import os
import unittest
from unittest import mock

from sqlalchemy.orm import Session

from core.errors import ApiException
from models import MealPlan
from services.meal_proposal_storage import MealProposalStore
from tests import test_meal_suggestions_db as fixtures


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable TEST_DATABASE_URL')
class PreparedTransactionDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.TodayPublicDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.TodayPublicDatabaseTests.asyncTearDown
    selection = fixtures.TodayPublicDatabaseTests.selection
    stock_for = fixtures.TodayPublicDatabaseTests.stock_for
    water_stock = fixtures.TodayPublicDatabaseTests.water_stock
    public = fixtures.TodayPublicDatabaseTests.public

    async def asyncSetUp(self):
        await fixtures.TodayPublicDatabaseTests.asyncSetUp(self)
        self.hook = None
        generate = self.service.generate
        async def prepared(*args, **kwargs):
            return await generate(*args, **kwargs, before_commit=self.hook)
        patch = mock.patch.object(self.service, 'generate', side_effect=prepared)
        patch.start()
        self.addCleanup(patch.stop)

    async def test_hook_receives_own_session_scope_status_and_provisional_ids_before_commit(self):
        self.stock_for('R019')
        observed = []
        def hook(db, context, deadline):
            deadline.check()
            self.assertEqual((context.household_id, context.kind, context.status),
                             (self.household_id, 'today', 'success'))
            self.assertEqual(len(context.suggestion_ids), 1)
            self.assertIsNotNone(db.get(MealPlan, int(context.plan_id)))
            with Session(self.engine) as other:
                self.assertIsNone(other.get(MealPlan, int(context.plan_id)))
            observed.append(context)
        self.hook = hook
        response = await self.public()
        self.assertEqual(observed[0].suggestion_ids, (response.suggestions[0].suggestion_id,))
        with Session(self.engine) as db:
            self.assertIsNotNone(db.get(MealPlan, int(observed[0].plan_id)))

    async def test_synthetic_downstream_error_preserves_previous_plan(self):
        self.stock_for('R019')
        old = await self.public()
        def hook(db, context, deadline):
            # Explicit synthetic ApiException, not a claim about #41's exceptions.
            raise ApiException(409, 'RECIPE_RESERVATION_EXPIRED', '合成した下流エラー')
        self.hook = hook
        with self.assertRaises(ApiException) as caught:
            await self.public()
        self.assertEqual(caught.exception.code, 'RECIPE_RESERVATION_EXPIRED')
        current = self.service.get_latest(self.user, kind='today', mode='normal')
        self.assertEqual(current.items[0].suggestion_id, old.suggestions[0].suggestion_id)
        self.assertIsNone(current.expires_at)

    async def test_callback_may_not_commit_even_if_it_suppresses_the_guard_error(self):
        self.stock_for('R019')
        old = await self.public()
        def hook(db, context, deadline):
            try:
                db.commit()
            except RuntimeError:
                pass
        self.hook = hook
        with self.assertRaises(ApiException) as caught:
            await self.public()
        self.assertEqual(caught.exception.code, 'INTERNAL_SERVER_ERROR')
        self.assertEqual(self.service.get_latest(self.user, kind='today', mode='normal').items[0].suggestion_id,
                         old.suggestions[0].suggestion_id)

    async def test_callback_rollback_cannot_be_adopted_as_a_saved_result(self):
        self.stock_for('R019')
        old = await self.public()
        self.hook = lambda db, context, deadline: db.rollback()
        with self.assertRaises(ApiException) as caught:
            await self.public()
        self.assertEqual(caught.exception.code, 'INTERNAL_SERVER_ERROR')
        self.assertEqual(self.service.get_latest(self.user, kind='today', mode='normal').items[0].suggestion_id,
                         old.suggestions[0].suggestion_id)

    async def test_deadline_after_callback_prevents_commit(self):
        self.stock_for('R019')
        old = await self.public()
        def hook(db, context, deadline):
            deadline.ends_at = deadline._clock() - 1
        self.hook = hook
        with self.assertRaises(ApiException) as caught:
            await self.public()
        self.assertEqual((caught.exception.status_code, caught.exception.code), (504, 'AI_SERVICE_UNAVAILABLE'))
        self.assertEqual(self.service.get_latest(self.user, kind='today', mode='normal').items[0].suggestion_id,
                         old.suggestions[0].suggestion_id)

    async def test_not_found_is_distinct_at_the_same_transaction_seam(self):
        self.selections = []
        observed = []
        def hook(db, context, deadline):
            observed.append(context)
            self.assertEqual((context.kind, context.status, context.suggestion_ids), ('today', 'not_found', ()))
        self.hook = hook
        response = await self.public()
        self.assertEqual(response.status, 'not_found')
        self.assertEqual(len(observed), 1)

    async def test_invalid_public_response_does_not_call_the_hook_or_replace_previous(self):
        self.stock_for('R019')
        old = await self.public()
        self.hook = mock.Mock()
        with mock.patch('services.meal_suggestions_service.build_today_response', side_effect=ValueError('synthetic')):
            with self.assertRaises(ApiException):
                await self.public()
        self.hook.assert_not_called()
        self.assertEqual(self.service.get_latest(self.user, kind='today', mode='normal').items[0].suggestion_id,
                         old.suggestions[0].suggestion_id)

    async def test_database_failure_in_hook_rolls_back_and_has_safe_public_error(self):
        from sqlalchemy.exc import OperationalError
        self.stock_for('R019')
        self.hook = mock.Mock(side_effect=OperationalError('synthetic-statement', {}, Exception('synthetic-private')))
        with self.assertRaises(ApiException) as caught:
            await self.public()
        self.assertEqual(caught.exception.code, 'INTERNAL_SERVER_ERROR')
        self.assertNotIn('synthetic-private', caught.exception.message)
        with Session(self.engine) as db:
            self.assertIsNone(MealProposalStore(db, self.household_id).get_latest(kind='today', mode='normal'))
