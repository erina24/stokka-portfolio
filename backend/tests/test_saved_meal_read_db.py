"""Real isolated PostgreSQL; synthetic Agent output, never real AI or demo data."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
import unittest
from unittest import mock

from sqlalchemy import delete, event, null, text, update
from sqlalchemy.orm import Session

from core.auth import CurrentUser
from core.errors import ApiException
from models import (CookLog, FamilyMember, Household, MealPlan, MealPlanItem, MealPlanStockUse, MemberDislike)
from services.meal_proposal_read import MealProposalReadService
from services.recipe_detail_public import RecipeDetailPublicService
from tests import test_meal_suggestions_db as fixture


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable PostgreSQL')
class SavedMealReadDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixture.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.TodayPublicDatabaseTests.tearDownClass.__func__)
    asyncSetUp = fixture.TodayPublicDatabaseTests.asyncSetUp
    asyncTearDown = fixture.TodayPublicDatabaseTests.asyncTearDown
    selection = fixture.TodayPublicDatabaseTests.selection
    stock_for = fixture.TodayPublicDatabaseTests.stock_for
    water_stock = fixture.TodayPublicDatabaseTests.water_stock
    public = fixture.TodayPublicDatabaseTests.public
    generate_internal = fixture.TodayPublicDatabaseTests.generate_internal

    def reader(self):
        return MealProposalReadService(session_factory=lambda: Session(self.engine, expire_on_commit=False))

    def read(self, kind='today', mode='normal', user=None):
        return self.reader().get_latest(user or self.user, kind=kind, mode=mode)

    async def test_generation_v2_detail_and_read_keep_historical_counts(self):
        self.stock_for('R019')
        response = await self.public()
        sid = response.suggestions[0].suggestion_id
        with Session(self.engine) as db:
            raw = db.get(MealPlanItem, int(sid)).calculation_snapshot
            self.assertEqual(raw['schema_version'], 2)
            self.assertEqual(raw['age_group_counts'], {'adult': 1, 'elementary': 0, 'preschool': 0})
            db.execute(update(FamilyMember).where(FamilyMember.id == self.adult.id).values(age_group='elementary'))
            db.commit()
        saved = self.read().proposal.items[0]
        self.assertEqual(saved.age_group_counts, response.suggestions[0].age_group_counts)
        with Session(self.engine) as db:
            detail = RecipeDetailPublicService(db).get_public(saved.recipe_id, user_uid=self.uid, suggestion_id=sid)
            self.assertEqual(detail.suggestion.age_group_counts, saved.age_group_counts)
            self.assertEqual(db.get(MealPlanItem, int(sid)).calculation_snapshot, raw)

    async def test_aggregated_alternative_is_only_for_disliked_children_not_infant(self):
        children = [FamilyMember(household_id=self.household_id, age_group=age, sort_order=i)
                    for i, age in enumerate(('elementary', 'elementary', 'preschool', 'infant'), 2)]
        self.db.add_all(children)
        self.db.flush()
        self.db.add_all([MemberDislike(family_member_id=m.id, kind='flavor', name='カレー', tag_code='curry')
                         for m in children[:3]])
        self.db.commit()
        self.stock_for('R003', 'R013')
        aid = str(self.recipe_ids['R013'])
        self.selections = [self.selection('R003', alternatives=[{'recipe_id': aid}, {'recipe_id': aid}])]
        response = await self.public()
        item = self.read().proposal.items[0]
        self.assertEqual(item.age_group_counts.model_dump(), {'adult': 1, 'elementary': 0, 'preschool': 0})
        self.assertEqual(len(item.alternatives), 1)
        alt = item.alternatives[0]
        self.assertEqual(alt.servings, Decimal('2.4'))
        self.assertEqual(alt.age_group_counts.model_dump(), {'adult': 0, 'elementary': 2, 'preschool': 1})
        self.assertEqual(set(alt.member_ids), {str(m.id) for m in children[:3]})
        self.assertEqual(alt.age_group_counts, response.suggestions[0].alternatives[0].age_group_counts)
        with Session(self.engine) as db:
            detail = RecipeDetailPublicService(db).get_public(item.recipe_id, user_uid=self.uid,
                                                             suggestion_id=item.suggestion_id)
            self.assertEqual(detail.suggestion.alternatives[0].age_group_counts, alt.age_group_counts)

    async def test_v1_and_null_never_infer_counts_or_rewrite_stored_json(self):
        self.stock_for('R019')
        sid = (await self.public()).suggestions[0].suggestion_id
        with Session(self.engine) as db:
            row = db.get(MealPlanItem, int(sid))
            v1 = {k: v for k, v in row.calculation_snapshot.items() if k not in ('age_group_counts', 'alternatives')}
            v1['schema_version'] = 1
            row.calculation_snapshot = v1
            db.commit()
        item = self.read().proposal.items[0]
        self.assertIsNone(item.age_group_counts)
        self.assertEqual(item.calculation_snapshot.member_ids, (str(self.adult.id),))
        with Session(self.engine) as db:
            detail = RecipeDetailPublicService(db).get_public(item.recipe_id, user_uid=self.uid, suggestion_id=sid)
            self.assertIsNone(detail.suggestion.age_group_counts)
            self.assertEqual(db.get(MealPlanItem, int(sid)).calculation_snapshot, v1)
            db.execute(update(MealPlanItem).where(MealPlanItem.id == int(sid)).values(calculation_snapshot=null()))
            db.commit()
        self.assertIsNone(self.read().proposal.items[0].age_group_counts)
        with Session(self.engine) as db:
            detail = RecipeDetailPublicService(db).get_public(item.recipe_id, user_uid=self.uid, suggestion_id=sid)
            self.assertIsNone(detail.suggestion.age_group_counts)
            self.assertIsNone(detail.suggestion.additional_ingredients)

    async def test_no_plan_and_saved_not_found_are_different_without_ai_or_usage_on_read(self):
        self.assertIsNone(self.read().proposal)
        self.stock_for('R019')
        self.selections = []
        await self.public()
        with mock.patch('services.meal_agent.MealAgentService.generate', side_effect=AssertionError('AI forbidden')), \
             mock.patch('services.usage_service.reserve', side_effect=AssertionError('quota forbidden')):
            result = self.read()
        self.assertEqual(result.proposal.status, 'not_found')
        self.assertEqual(result.proposal.items, ())
        self.assertEqual(result.cooking_states, ())

    async def test_kind_mode_and_household_are_separated_expiry_has_no_http_policy(self):
        self.stock_for('R019')
        await self.public()
        self.assertIsNone(self.read(kind='three_days', mode='no_fire').proposal)
        self.assertIsNone(self.read(kind='three_days', mode='no_cooking_water').proposal)
        with self.assertRaises(ApiException) as error:
            self.read(user=CurrentUser('uninitialized-synthetic-uid', None))
        self.assertEqual(error.exception.code, 'ACCOUNT_NOT_INITIALIZED')
        expired = datetime.now(timezone.utc) - timedelta(seconds=1)
        with Session(self.engine) as db:
            db.execute(update(MealPlan).where(MealPlan.household_id == self.household_id).values(expires_at=expired))
            db.commit()
        self.assertEqual(self.read().proposal.expires_at, expired)

    async def test_reader_is_read_only_and_does_not_lock_household(self):
        self.stock_for('R019')
        await self.public()
        sql = []
        def record(conn, cursor, statement, parameters, context, executemany):
            sql.append(statement.upper())
        event.listen(self.engine, 'before_cursor_execute', record)
        try:
            first = self.read()
            second = self.read()
        finally:
            event.remove(self.engine, 'before_cursor_execute', record)
        self.assertEqual(first, second)
        self.assertTrue(any('REPEATABLE READ, READ ONLY' in s for s in sql))
        self.assertFalse(any('FOR SHARE' in s or 'FOR UPDATE' in s or 'FOR KEY SHARE' in s for s in sql))
        self.assertFalse(any(s.lstrip().startswith(('INSERT ', 'UPDATE ', 'DELETE ')) for s in sql))

    async def test_cooked_status_and_effective_versions_are_read_without_deduction(self):
        stocks = self.stock_for('R019')
        await self.public()
        item = self.read().proposal.items[0]
        with Session(self.engine) as db:
            db.add(CookLog(household_id=self.household_id, meal_plan_item_id=int(item.suggestion_id),
                           suggestion_id=int(item.suggestion_id), recipe_id=int(item.recipe_id),
                           servings=item.servings, idempotency_key='synthetic-read-only-state', request_hash='a' * 64))
            db.execute(update(MealPlanStockUse).where(MealPlanStockUse.meal_plan_item_id == int(item.suggestion_id))
                       .values(expected_stock_version=2))
            db.commit()
        result = self.read()
        self.assertTrue(result.cooking_states[0].is_cooked)
        self.assertIsNotNone(result.cooking_states[0].cooked_at)
        self.assertTrue(all(u.stock_version == 1 and u.expected_stock_version == 2
                            for u in result.proposal.items[0].stock_uses))
        with Session(self.engine) as db:
            self.assertTrue(all(db.get(type(s), s.id).quantity == s.quantity for s in stocks))

    async def test_deleted_member_does_not_recalculate_historical_counts(self):
        self.stock_for('R019')
        sid = (await self.public()).suggestions[0].suggestion_id
        with Session(self.engine) as db:
            db.execute(delete(FamilyMember).where(FamilyMember.id == self.adult.id))
            db.commit()
        item = self.read().proposal.items[0]
        self.assertEqual(item.calculation_snapshot.member_ids, ())
        self.assertEqual(item.age_group_counts.adult, 1)
        with Session(self.engine) as db:
            self.assertEqual(db.get(MealPlanItem, int(sid)).calculation_snapshot['member_ids'], [str(self.adult.id)])

    async def test_household_isolation_and_corrupt_snapshot_have_safe_boundaries(self):
        from services.account_repository import SqlAccountRepository
        self.stock_for('R019')
        sid = (await self.public()).suggestions[0].suggestion_id
        with Session(self.engine) as db:
            other, _ = SqlAccountRepository(db).create_if_absent(self.uid + '-other', None)
        try:
            self.assertIsNone(self.read(user=CurrentUser(self.uid + '-other', None)).proposal)
            with Session(self.engine) as db:
                row = db.get(MealPlanItem, int(sid))
                row.calculation_snapshot = dict(row.calculation_snapshot, schema_version=3,
                                                private_value='SYNTHETIC_PRIVATE_VALUE')
                db.commit()
            with self.assertRaises(ApiException) as caught:
                self.read()
            self.assertEqual((caught.exception.status_code, caught.exception.code), (500, 'INTERNAL_SERVER_ERROR'))
            self.assertNotIn('SYNTHETIC_PRIVATE_VALUE', str(caught.exception))
        finally:
            with Session(self.engine) as db:
                db.execute(delete(Household).where(Household.id == other.household_id))
                db.commit()

    async def test_replacement_during_read_uses_one_snapshot_without_blocking_writer(self):
        from schemas.meal_proposals import MealProposalToSave
        from services.meal_proposal_storage import MealProposalStore
        self.stock_for('R019')
        sid = (await self.public()).suggestions[0].suggestion_id
        fired = False
        def replace_after_parent(conn, cursor, statement, parameters, context, executemany):
            nonlocal fired
            if not fired and 'ORDER BY MEAL_PLANS.ID DESC' in statement.upper():
                fired = True
                with Session(self.engine) as db:
                    db.execute(text("SET LOCAL lock_timeout = '2s'"))
                    MealProposalStore(db, self.household_id).replace_latest(
                        MealProposalToSave(kind='today', mode='normal', status='not_found', items=()))
                    db.commit()
        event.listen(self.engine, 'after_cursor_execute', replace_after_parent)
        try:
            old = self.read()
        finally:
            event.remove(self.engine, 'after_cursor_execute', replace_after_parent)
        self.assertTrue(fired)
        self.assertEqual(old.proposal.items[0].suggestion_id, sid)
        new = self.read()
        self.assertNotEqual(old.proposal.plan_id, new.proposal.plan_id)
        self.assertEqual(new.proposal.status, 'not_found')

    async def test_three_day_reverse_cooking_read_versions_and_idempotency(self):
        from schemas.cook_completion import CookCompleteRequest
        from services.cook_completion_service import CookCompletionService
        self.stock_for('R019')
        self.selections = [self.selection('R019', day=1, meal=meal) for meal in ('breakfast', 'lunch')]
        generated = await self.generate_internal(kind='three_days')
        self.assertEqual(generated.domain_status, 'verified')
        before = self.read(kind='three_days')
        self.assertEqual(len(before.proposal.items), 2)
        self.assertEqual(len(before.proposal.unfilled_slots), 7)
        first = before.proposal.items[1]
        request = CookCompleteRequest(suggestion_id=first.suggestion_id, idempotency_key='reverse-lunch',
                                      expected_stock_versions=[{'stock_id':u.stock_id,
                                                               'version':u.expected_stock_version}
                                                              for u in first.stock_uses])
        with Session(self.engine) as db:
            result = CookCompletionService(db).complete(self.household_id, int(first.recipe_id), request)
        after = self.read(kind='three_days')
        self.assertEqual([s.is_cooked for s in after.cooking_states], [False, True])
        self.assertTrue(all(u.stock_version == 1 and u.expected_stock_version == 2
                            for u in after.proposal.items[0].stock_uses))
        with Session(self.engine) as db:
            pending = after.proposal.items[0]
            detail = RecipeDetailPublicService(db).get_public(pending.recipe_id, user_uid=self.uid,
                                                              suggestion_id=pending.suggestion_id)
            self.assertTrue(all(u.stock_version == 2 for u in detail.suggestion.stock_uses))
            self.assertEqual(detail.suggestion.age_group_counts, pending.age_group_counts)
            replay = CookCompletionService(db).complete(self.household_id, int(first.recipe_id), request)
            self.assertEqual(replay, result)
        next_request = CookCompleteRequest(suggestion_id=pending.suggestion_id, idempotency_key='reverse-breakfast',
                                           expected_stock_versions=[{'stock_id':u.stock_id,
                                                                    'version':u.expected_stock_version}
                                                                   for u in pending.stock_uses])
        with Session(self.engine) as db:
            CookCompletionService(db).complete(self.household_id, int(pending.recipe_id), next_request)
        self.assertTrue(all(s.is_cooked for s in self.read(kind='three_days').cooking_states))
        self.assertTrue(all(u.stock_version == 1 for item in self.read(kind='three_days').proposal.items
                            for u in item.stock_uses))
        with Session(self.engine) as db, self.assertRaises(ApiException) as caught:
            CookCompletionService(db).complete(self.household_id, int(first.recipe_id),
                request.model_copy(update={'idempotency_key':'different-key'}))
        self.assertEqual(caught.exception.code, 'SUGGESTION_ALREADY_COOKED')

    async def test_snapshot_store_rejects_fabricated_age_groups_without_replacing_old_plan(self):
        from schemas.meal_proposals import MealItemToSave, MealProposalToSave
        from schemas.meal_suggestions import AgeGroupCounts
        from services.meal_proposal_storage import MealProposalStore
        self.stock_for('R019')
        await self.public()
        old = self.read().proposal
        item = old.items[0]
        corrupted = item.calculation_snapshot.model_copy(update={
            'age_group_counts':AgeGroupCounts(adult=0, elementary=1, preschool=0)})
        data = MealProposalToSave(kind='today', mode='normal', status='success', items=(
            MealItemToSave(recipe_id=item.recipe_id, servings=item.servings, rank=1,
                           calculation_snapshot=corrupted),))
        with Session(self.engine) as db, self.assertRaises(ValueError):
            MealProposalStore(db, self.household_id).replace_latest(data)
        self.assertEqual(self.read().proposal.plan_id, old.plan_id)

    async def test_public_detail_http_has_v2_counts_and_nullable_legacy_counts(self):
        from fastapi.testclient import TestClient
        from core import auth
        from main import app
        from routers import recipe_detail
        self.stock_for('R019')
        item = (await self.public()).suggestions[0]
        def test_db():
            with Session(self.engine) as db:
                yield db
        with mock.patch.object(recipe_detail, 'get_db', test_db), \
             mock.patch.object(auth, 'verify_token', return_value={'uid':self.uid}), TestClient(app) as client:
            response = client.get('/v1/recipes/' + item.recipe_id + '?suggestion_id=' + item.suggestion_id,
                                  headers={'Authorization':'Bearer synthetic-test-token'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['suggestion']['age_group_counts'], item.age_group_counts.model_dump())
            with Session(self.engine) as db:
                db.execute(update(MealPlanItem).where(MealPlanItem.id == int(item.suggestion_id))
                           .values(calculation_snapshot=null()))
                db.commit()
            response = client.get('/v1/recipes/' + item.recipe_id + '?suggestion_id=' + item.suggestion_id,
                                  headers={'Authorization':'Bearer synthetic-test-token'})
            self.assertEqual(response.status_code, 200)
            self.assertIn('age_group_counts', response.json()['suggestion'])
            self.assertIsNone(response.json()['suggestion']['age_group_counts'])
            self.assertIsNone(response.json()['suggestion']['additional_ingredients'])
