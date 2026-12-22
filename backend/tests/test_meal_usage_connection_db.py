"""Real #151 functions + proposal transaction; only Agent/Firebase are synthetic.

Run against disposable PostgreSQL only. Reuses the official-seed integration
fixtures; no quota tables or shared usage functions are reimplemented.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import threading
import unittest
from unittest import mock

from sqlalchemy import event, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from core.errors import ApiException
from models import AppSetting, Household, SuggestionUse
from services import usage_service
from services.meal_proposal_storage import MealProposalStore
from services.meal_suggestions_service import MealSuggestionsService
from services.meal_usage import MealUsageReservation
from tests import test_meal_suggestions_db as fixtures


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable TEST_DATABASE_URL')
class SharedMealUsageDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.TodayPublicDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.TodayPublicDatabaseTests.asyncTearDown
    selection = fixtures.TodayPublicDatabaseTests.selection
    stock_for = fixtures.TodayPublicDatabaseTests.stock_for
    water_stock = fixtures.TodayPublicDatabaseTests.water_stock

    async def asyncSetUp(self):
        await fixtures.TodayPublicDatabaseTests.asyncSetUp(self)
        self.public_service = MealSuggestionsService(integration=self.service)
        self.ai_calls = 0
        self.ai_hook = None
        self.ai_error = None

    def quota(self):
        with Session(self.engine) as db:
            return usage_service.get_quota(db, self.household_id, 'recipe')

    def latest_id(self):
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_latest(kind='today', mode='normal')
            return saved.plan_id if saved else None

    async def public(self, *, max_results=3):
        from core.meal_context import verify_context
        from services.mastra_client import MastraHttpClient
        from services.meal_agent_scope import scoped_search
        from tests.test_meal_agent import ENV, output

        async def respond(client, payload, *, headers, deadline):
            self.ai_calls += 1
            self.active_deadline = deadline
            with Session(self.engine) as db:
                quota = usage_service.get_quota(db, self.household_id, 'recipe')
                self.assertGreaterEqual(quota.reserved, 1, 'AI must be preceded by committed reservation')
                # AI wait must not retain the family lock from reserve().
                db.scalar(select(Household.id).where(Household.id == self.household_id).with_for_update(nowait=True))
            if self.ai_hook:
                await self.ai_hook()
            if self.ai_error:
                raise self.ai_error
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            return output(self.selections)

        with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
            return await self.public_service.generate(self.user, max_results=max_results)

    async def test_real_reservation_precedes_ai_and_success_commits_both_once(self):
        self.stock_for('R019')
        committed = []
        def after_commit(db):
            if not db.in_nested_transaction():
                committed.append(db)
        original = usage_service.complete
        event.listen(Session, 'after_commit', after_commit)
        try:
            with mock.patch.object(usage_service, 'complete', wraps=original) as complete:
                response = await self.public()
            completed_db = complete.call_args.args[0]
            self.assertIs(type(complete.call_args.args[3]), int)
            self.assertEqual(sum(db is completed_db for db in committed), 1)
        finally:
            event.remove(Session, 'after_commit', after_commit)
        self.assertEqual(response.status, 'success')
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))
        self.assertIsNotNone(self.latest_id())
        with Session(self.engine) as db:
            row = db.scalar(select(SuggestionUse).where(SuggestionUse.household_id == self.household_id))
            self.assertEqual((row.kind, row.status), ('today', 'completed'))

    async def test_not_found_is_persisted_but_not_counted(self):
        self.selections = []
        response = await self.public()
        self.assertEqual(response.status, 'not_found')
        self.assertEqual((self.quota().used, self.quota().reserved), (0, 0))
        self.assertIsNotNone(self.latest_id())

    async def test_ai_failure_releases_without_replacing_previous_proposal(self):
        from services.mastra_client import MastraConnectionError, MastraResponseError
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        for error in (MastraConnectionError('synthetic'), MastraResponseError('synthetic')):
            self.ai_error = error
            with self.subTest(error=type(error).__name__), self.assertRaises(ApiException):
                await self.public()
            self.assertEqual(self.latest_id(), old)
            self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_reservation_expiry_at_completion_preserves_previous_proposal(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        async def expire():
            with Session(self.engine) as db:
                minutes = db.get(AppSetting, 'recipe_reservation_minutes').value
                db.execute(update(SuggestionUse).where(SuggestionUse.household_id == self.household_id,
                           SuggestionUse.status == 'reserved').values(
                               used_at=datetime.now(timezone.utc) - timedelta(minutes=minutes, seconds=1)))
                db.commit()
        self.ai_hook = expire
        with self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual((error.exception.status_code, error.exception.code), (409, 'RECIPE_RESERVATION_EXPIRED'))
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_save_failure_rolls_back_before_release_commit(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        original = MealProposalStore.replace_latest
        def fail_after_save(store, proposal):
            original(store, proposal)
            raise OperationalError('SYNTHETIC_PRIVATE_SQL', {}, Exception('SYNTHETIC_PRIVATE_VALUE'))
        with mock.patch.object(MealProposalStore, 'replace_latest', fail_after_save), self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual(error.exception.status_code, 500)
        self.assertNotIn('PRIVATE', error.exception.message)
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_response_validation_failure_is_before_shared_complete(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        with mock.patch('services.meal_suggestions_service.build_today_response', side_effect=ValueError('synthetic')), \
                mock.patch.object(usage_service, 'complete', wraps=usage_service.complete) as complete, \
                self.assertRaises(ApiException):
            await self.public()
        complete.assert_not_called()
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_complete_sql_failure_rolls_back_proposal_and_usage_together(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        def fail(db, household_id, kind, reservation_id):
            db.execute(update(SuggestionUse).where(SuggestionUse.id == reservation_id).values(status='completed'))
            raise OperationalError('SYNTHETIC_PRIVATE_SQL', {}, Exception('synthetic'))
        with mock.patch.object(usage_service, 'complete', fail), self.assertRaises(ApiException):
            await self.public()
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_failure_after_successful_commit_is_not_claimed_as_rollback(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        original = usage_service.complete
        def committed_then_lost(db, household_id, kind, reservation_id):
            original(db, household_id, kind, reservation_id)
            raise RuntimeError('synthetic lost commit acknowledgement')
        reservation = MealUsageReservation(self.service.session_factory, kind='today')
        released_counts = []
        original_release = usage_service.release
        def record_release(*args):
            count = original_release(*args)
            released_counts.append(count)
            return count
        with (mock.patch('services.meal_suggestions_service.MealUsageReservation', return_value=reservation),
              mock.patch.object(usage_service, 'complete', committed_then_lost),
              mock.patch.object(usage_service, 'release', record_release),
              self.assertRaises(ApiException) as caught):
            await self.public()
        self.assertEqual(caught.exception.status_code, 500)
        self.assertNotEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (2, 0))
        self.assertEqual(released_counts, [0])
        self.assertEqual(reservation.state, 'unknown')
        self.assertFalse(reservation.finished)

    async def test_502_diagnostic_distinguishes_release_from_missing_reserved_row(self):
        import json
        import logging
        from services.mastra_client import MastraResponseError
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        logger = logging.getLogger('services.meal_suggestions_service')
        for missing in (False, True):
            reservation = MealUsageReservation(self.service.session_factory, kind='today')
            async def remove_reserved():
                with Session(self.engine) as db:
                    self.assertEqual(usage_service.release(db, self.household_id, 'recipe', reservation.reservation_id), 1)
            self.ai_hook = remove_reserved if missing else None
            self.ai_error = MastraResponseError('PRIVATE_AI_BODY')
            with (self.subTest(missing=missing),
                  mock.patch('services.meal_suggestions_service.MealUsageReservation', return_value=reservation),
                  mock.patch.object(logger, 'disabled', False),
                  self.assertLogs(logger, level='WARNING') as logs,
                  self.assertRaises(ApiException) as caught):
                await self.public()
            self.assertEqual((caught.exception.status_code, caught.exception.code), (502, 'AI_OUTPUT_INVALID'))
            row = json.loads(logs.output[-1].split(':', 2)[-1])
            self.assertEqual(row['reservation'], 'unknown' if missing else 'released')
            self.assertEqual(row['plan_saved'], False)
            self.assertEqual(reservation.finished, not missing)
            self.assertNotIn('PRIVATE_AI_BODY', str(logs.output))
            self.assertEqual(self.latest_id(), old)
            self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_fixed_502_sink_failure_preserves_cleanup_and_previous_proposal(self):
        from services.mastra_client import MastraResponseError
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        self.ai_error = MastraResponseError('PRIVATE_AI_BODY')
        reservation = MealUsageReservation(self.service.session_factory, kind='today')
        with (mock.patch('services.meal_suggestions_service.MealUsageReservation', return_value=reservation),
              mock.patch('services.meal_suggestions_service.logger.warning', side_effect=RuntimeError('PRIVATE_LOG_ERROR')),
              self.assertRaises(ApiException) as caught):
            await self.public()
        self.assertEqual((caught.exception.status_code, caught.exception.code), (502, 'AI_OUTPUT_INVALID'))
        self.assertEqual(reservation.state, 'released')
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))
        self.assertNotIn('PRIVATE', caught.exception.message)

    def fill_quota(self, *, reserved=False, leave=0):
        now = datetime.now(timezone.utc)
        with Session(self.engine) as db:
            quota = usage_service.get_quota(db, self.household_id, 'recipe')
            db.add_all([SuggestionUse(household_id=self.household_id, kind='today', used_at=now,
                                     status='reserved' if reserved else 'completed',
                                     completed_at=None if reserved else now) for _ in range(quota.limit - quota.used - quota.reserved - leave)])
            db.commit()

    async def test_confirmed_limit_429_prevents_ai(self):
        self.fill_quota()
        with self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual((error.exception.status_code, error.exception.code), (429, 'RECIPE_LIMIT_EXCEEDED'))
        self.assertEqual(self.ai_calls, 0)

    async def test_reserved_limit_429_is_distinct_and_prevents_ai(self):
        self.fill_quota(reserved=True)
        with self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual((error.exception.status_code, error.exception.code), (429, 'RECIPE_SLOT_BUSY'))
        self.assertEqual(self.ai_calls, 0)

    async def test_parallel_same_household_last_slot_is_reserved_once(self):
        self.stock_for('R019')
        self.fill_quota(leave=1)
        started, proceed = asyncio.Event(), asyncio.Event()
        async def wait():
            started.set()
            await proceed.wait()
        self.ai_hook = wait
        first = asyncio.create_task(self.public())
        try:
            await asyncio.wait_for(started.wait(), 5)
            with self.assertRaises(ApiException) as error:
                await self.public()
            self.assertEqual(error.exception.code, 'RECIPE_SLOT_BUSY')
        finally:
            proceed.set()
            await first
        self.assertEqual(self.ai_calls, 1)
        quota = self.quota()
        self.assertEqual((quota.used, quota.reserved), (quota.limit, 0))

    async def test_cancel_during_ai_releases_without_overwriting_old_proposal(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        started = asyncio.Event()
        async def wait():
            started.set()
            await asyncio.Event().wait()
        self.ai_hook = wait
        task = asyncio.create_task(self.public())
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_partial_three_days_uses_shared_complete_and_distinct_kind(self):
        from core.meal_deadline import MealDeadline
        from services.meal_usage import MealUsageReservation
        from services.mastra_client import MastraHttpClient
        from tests.test_meal_agent import output
        self.stock_for('R019')
        reservation = MealUsageReservation(self.service.session_factory, kind='three_days')
        deadline = MealDeadline(240)
        await reservation.reserve(self.user, deadline)
        selections = [self.selection('R019', day=1, meal='breakfast')]
        async def respond(client, payload, *, headers, deadline):
            from core.meal_context import verify_context
            from services.meal_agent_scope import scoped_search
            from tests.test_meal_agent import ENV
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            return output(selections)
        try:
            with mock.patch.object(MastraHttpClient, 'post_json_async', respond):
                result = await self.service.generate(self.user, kind='three_days', mode='normal',
                                                     parent_deadline=deadline,
                                                     transaction_finalizer=reservation.finalize)
            self.assertEqual(result.saved.status, 'partial')
            self.assertEqual(len(result.saved.items), 1)
            self.assertTrue(reservation.finished)
            self.assertEqual(reservation.state, 'completed')
            with Session(self.engine) as db:
                row = db.get(SuggestionUse, reservation.reservation_id)
                self.assertEqual((row.kind, row.status), ('three_days', 'completed'))
            self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))
        finally:
            await reservation.cleanup()

    async def test_other_household_is_not_blocked_by_this_households_limit(self):
        from sqlalchemy import delete
        from core.auth import CurrentUser
        from models import FamilyMember
        from services.account_repository import SqlAccountRepository
        from uuid import uuid4
        self.fill_quota()
        original_user, original_household = self.user, self.household_id
        uid = 'usage-other-' + uuid4().hex
        with Session(self.engine) as db:
            account, _ = SqlAccountRepository(db).create_if_absent(uid, None)
            db.get(Household, account.household_id).cooking_time_minutes = 30
            db.add(FamilyMember(household_id=account.household_id, age_group='adult'))
            db.commit()
        try:
            self.user, self.household_id, self.selections = CurrentUser(uid, None), account.household_id, []
            response = await self.public()
            self.assertEqual(response.status, 'not_found')
            self.assertEqual((self.quota().used, self.quota().reserved), (0, 0))
            with Session(self.engine) as db:
                old_quota = usage_service.get_quota(db, original_household, 'recipe')
                self.assertEqual((old_quota.used, old_quota.reserved), (old_quota.limit, 0))
        finally:
            self.user, self.household_id = original_user, original_household
            with Session(self.engine) as db:
                db.execute(delete(Household).where(Household.id == account.household_id))
                db.commit()

    async def test_exact_reservation_expiry_boundary_is_409_and_rollback(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        fixed = datetime.now(timezone.utc)
        async def expire():
            with Session(self.engine) as db:
                minutes = db.get(AppSetting, 'recipe_reservation_minutes').value
                db.execute(update(SuggestionUse).where(SuggestionUse.household_id == self.household_id,
                           SuggestionUse.status == 'reserved').values(used_at=fixed - timedelta(minutes=minutes)))
                db.commit()
        self.ai_hook = expire
        with mock.patch.object(usage_service, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = fixed
            with self.assertRaises(ApiException) as error:
                await self.public()
        self.assertEqual(error.exception.code, 'RECIPE_RESERVATION_EXPIRED')
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_deadline_before_finalization_does_not_complete(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        async def expire():
            self.active_deadline.ends_at = self.active_deadline._clock() - 1
        self.ai_hook = expire
        with mock.patch.object(usage_service, 'complete', wraps=usage_service.complete) as complete, \
                self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual(error.exception.status_code, 504)
        complete.assert_not_called()
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_cancellation_waits_for_save_worker_before_releasing(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        started, proceed = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        original = MealProposalStore.replace_latest
        def pause(store, proposal):
            saved = original(store, proposal)
            loop.call_soon_threadsafe(started.set)
            if not proceed.wait(5):
                raise RuntimeError('test worker wait exceeded')
            return saved
        with mock.patch.object(MealProposalStore, 'replace_latest', pause):
            task = asyncio.create_task(self.public())
            try:
                await asyncio.wait_for(started.wait(), 5)
                task.cancel()
                await asyncio.sleep(0.01)
                self.assertFalse(task.done(), 'cleanup must wait until proposal worker rolls back')
            finally:
                proceed.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_cancel_after_commit_keeps_both_committed_records(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        started, proceed = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        original = usage_service.complete
        def pause_after_commit(*args):
            original(*args)
            loop.call_soon_threadsafe(started.set)
            if not proceed.wait(5):
                raise RuntimeError('test worker wait exceeded')
        with mock.patch.object(usage_service, 'complete', pause_after_commit):
            task = asyncio.create_task(self.public())
            try:
                await asyncio.wait_for(started.wait(), 5)
                task.cancel()
                await asyncio.sleep(0.01)
                self.assertFalse(task.done())
            finally:
                proceed.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertNotEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (2, 0))

    async def test_release_failure_cannot_commit_failed_not_found_replacement(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        self.selections = []
        with mock.patch.object(usage_service, 'release', side_effect=OperationalError(
            'SYNTHETIC_PRIVATE_SQL', {}, Exception('SYNTHETIC_PRIVATE_VALUE'),
        )), mock.patch('services.meal_suggestions_service.logger.disabled', False), \
                self.assertLogs('services.meal_suggestions_service', level='ERROR') as logs, \
                self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual(error.exception.status_code, 500)
        self.assertNotIn('PRIVATE', error.exception.message + str(logs.output))
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 1))

    async def test_cancel_after_reservation_commit_waits_then_releases_without_ai(self):
        started, proceed = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        original = usage_service.reserve
        def pause_after_reserve(*args, **kwargs):
            rid = original(*args, **kwargs)
            loop.call_soon_threadsafe(started.set)
            if not proceed.wait(5):
                raise RuntimeError('test worker wait exceeded')
            return rid
        with mock.patch.object(usage_service, 'reserve', pause_after_reserve):
            task = asyncio.create_task(self.public())
            try:
                await asyncio.wait_for(started.wait(), 5)
                task.cancel()
                await asyncio.sleep(0.01)
                self.assertFalse(task.done())
            finally:
                proceed.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.ai_calls, 0)
        self.assertIsNone(self.latest_id())
        self.assertEqual((self.quota().used, self.quota().reserved), (0, 0))

    async def test_main_http_entry_uses_shared_usage_and_preserves_401_422(self):
        from fastapi.testclient import TestClient
        from core import auth
        from core.meal_context import verify_context
        from services.mastra_client import MastraHttpClient
        from services.meal_agent_scope import scoped_search
        from tests.test_meal_agent import ENV, output
        from tests.test_meal_suggestions import main, meal_suggestions
        self.stock_for('R019')
        async def respond(client, payload, *, headers, deadline):
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            with Session(self.engine) as db:
                scoped_search(db, context)
            return output(self.selections)
        with mock.patch.dict(main.app.dependency_overrides, {
            meal_suggestions.get_meal_suggestions_service: lambda: self.public_service,
        }), mock.patch.object(auth, 'verify_token', return_value={'uid': self.uid}), \
                mock.patch.object(MastraHttpClient, 'post_json_async', respond), \
                TestClient(main.app, raise_server_exceptions=True) as client:
            headers = {'Authorization': 'Bearer synthetic-test-token'}
            self.assertEqual(client.post('/v1/meal-suggestions', json={}).status_code, 401)
            bad = client.post('/v1/meal-suggestions', headers=headers, json={'max_results': 0})
            self.assertEqual(bad.status_code, 422)
            self.assertEqual((self.quota().used, self.quota().reserved), (0, 0))
            response = client.post('/v1/meal-suggestions', headers=headers, json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['status'], 'success')
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_unretrieved_ai_id_releases_reservation_without_replacement(self):
        self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        self.selections = [{'recipe_id': '9223372036854775807', 'reason': 'synthetic', 'alternatives': []}]
        with self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual((error.exception.status_code, error.exception.code), (502, 'AI_OUTPUT_INVALID'))
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))

    async def test_stock_changed_during_ai_releases_and_preserves_previous_proposal(self):
        from models import StockItem
        stocks = self.stock_for('R019')
        await self.public()
        old = self.latest_id()
        async def edit():
            with Session(self.engine) as db:
                db.execute(update(StockItem).where(StockItem.id == stocks[0].id).values(version=StockItem.version + 1))
                db.commit()
        self.ai_hook = edit
        with self.assertRaises(ApiException) as error:
            await self.public()
        self.assertEqual((error.exception.status_code, error.exception.code), (409, 'STOCK_CONFLICT'))
        self.assertEqual(self.latest_id(), old)
        self.assertEqual((self.quota().used, self.quota().reserved), (1, 0))


if __name__ == '__main__':
    unittest.main()
