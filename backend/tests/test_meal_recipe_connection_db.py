"""#138 generation -> same-worktree detail HTTP -> #136 cooking on dedicated DB.

Child Uvicorn serves the integrated main.app. Only AI/Firebase are mocked;
DB search, calculation, persistence, quota and cooking use production services.
"""

import http.client
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from core import auth
from services.meal_proposal_storage import MealProposalStore
from services.meal_suggestions_service import MealSuggestionsService
from tests import test_meal_plans_db as fixtures

DETAIL_BACKEND = str(Path(__file__).resolve().parents[1])


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable PostgreSQL')
class MealRecipeConnectionDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.ThreeDayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.ThreeDayPublicDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.ThreeDayPublicDatabaseTests.asyncTearDown
    selection = fixtures.ThreeDayPublicDatabaseTests.selection
    stock_for = fixtures.ThreeDayPublicDatabaseTests.stock_for
    water_stock = fixtures.ThreeDayPublicDatabaseTests.water_stock

    async def asyncSetUp(self):
        await fixtures.ThreeDayPublicDatabaseTests.asyncSetUp(self)
        self.app = importlib.import_module('main').app
        from routers.meal_suggestions import get_meal_suggestions_service
        patch = mock.patch.dict(self.app.dependency_overrides, {
            get_meal_suggestions_service: lambda: MealSuggestionsService(integration=self.service),
        })
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(auth, 'verify_token', return_value={'uid': self.uid})
        patch.start()
        self.addCleanup(patch.stop)
        self.client = TestClient(self.app, raise_server_exceptions=True)
        self.addCleanup(self.client.close)
        self.headers = {'Authorization': 'Bearer synthetic-token'}
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen(32)
        self.port = sock.getsockname()[1]
        script = """
import os,sys,uvicorn
os.chdir(sys.argv[1]);sys.path.insert(0,sys.argv[1])
from main import app
from core import auth
# Synthetic verification only: the token is a fixture UID, never a real token.
auth.verify_token=lambda token:{'uid':token}
uvicorn.run(app,fd=int(sys.argv[2]),log_level='info',access_log=True)
"""
        self.child = subprocess.Popen([sys.executable, '-c', script, DETAIL_BACKEND, str(sock.fileno())],
                                      pass_fds=(sock.fileno(),), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        sock.close()
        self.addCleanup(self.stop_child)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if self.detail_http('GET', '/openapi.json')[0] == 200:
                    break
            except (OSError, http.client.HTTPException):
                time.sleep(0.05)
        else:
            raise AssertionError('Integrated detail HTTP service did not start')

    def stop_child(self):
        self.child.terminate()
        try:
            self.child.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.communicate(timeout=5)

    def detail_http(self, method, path, body=None, uid=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=2)
        try:
            connection.request(method, path, body=None if body is None else json.dumps(body), headers={
                'Authorization': 'Bearer ' + (uid or self.uid), 'Content-Type': 'application/json',
            })
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def generate(self, *, kind='today', mode='normal'):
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
            response = self.client.post('/v1/meal-suggestions' if kind == 'today' else '/v1/meal-plans',
                                        headers=self.headers, json={} if kind == 'today' else {'mode': mode})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def complete_body(self, suggestion, *, key):
        uses = suggestion['stock_uses']
        return dict(suggestion_id=suggestion['suggestion_id'], idempotency_key=key,
                    expected_stock_versions=[dict(stock_id=u['stock_id'], version=u['stock_version'])
                                             for u in uses if u['quantity'] is not None], bulk_remaining_updates=[])

    async def test_today_detail_complete_and_idempotent_replay(self):
        self.stock_for('R019')
        self.selections = [self.selection('R019')]
        item = self.generate()['suggestions'][0]
        path = f"/v1/recipes/{item['recipe_id']}?suggestion_id={item['suggestion_id']}"
        status, detail = self.detail_http('GET', path)
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail['suggestion']['mode'], 'normal')
        self.assertEqual(detail['suggestion']['stock_uses'], item['stock_uses'])
        self.assertEqual(detail['suggestion']['servings'], item['servings'])
        self.assertEqual(detail['suggestion']['additional_ingredients'], item['additional_ingredients'])
        self.assertEqual(detail['suggestion']['member_ids'], [str(self.adult.id)])
        self.assertEqual(detail['suggestion']['shortages'], [])
        self.assertEqual(detail['suggestion']['cooking_water_ml'], 0)
        body = self.complete_body(detail['suggestion'], key='today-detail-complete')
        target = f"/v1/recipes/{item['recipe_id']}/complete"
        status, completed = self.detail_http('POST', target, body)
        self.assertEqual(status, 200, completed)
        self.assertEqual(self.detail_http('POST', target, body), (200, completed))

    async def test_today_piece_80_1_8_portions_saves_two_and_cooks_78_idempotently(self):
        from models import FamilyMember, MealPlanStockUse, StockItem, Unit
        from sqlalchemy import select
        self.db.add(FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=2))
        self.db.commit()
        rows = self.stock_for('R019', 'R020', quantity=80)
        rice = next(row for row in rows if row.unit_id == self.db.scalar(
            select(Unit.id).where(Unit.code == 'piece')))
        self.selections = [self.selection('R019'), self.selection('R020')]
        items = self.generate()['suggestions']
        for item in items:
            self.assertEqual(item['servings'], 1.8)
            use = next(use for use in item['stock_uses'] if use['stock_id'] == str(rice.id))
            self.assertEqual((use['quantity'], use['unit_code'], use['calculation_status']), (2, 'piece', 'verified'))
            detail = self.detail_for(item)
            self.assertEqual(detail['stock_uses'], item['stock_uses'])
            with Session(self.engine) as db:
                saved = db.scalar(select(MealPlanStockUse).where(
                    MealPlanStockUse.meal_plan_item_id == int(item['suggestion_id']),
                    MealPlanStockUse.stock_item_id == rice.id))
                self.assertEqual(saved.quantity, 2)
                self.assertEqual(db.get(StockItem, rice.id).quantity, 80)  # Generation never deducts.
        item = items[0]
        body = self.complete_body(self.detail_for(item), key='piece-today-complete')
        path = f"/v1/recipes/{item['recipe_id']}/complete"
        status, completed = self.detail_http('POST', path, body)
        self.assertEqual(status, 200, completed)
        updated = next(stock for stock in completed['updated_stocks'] if stock['stock_id'] == str(rice.id))
        self.assertEqual(updated['quantity'], 78)
        self.assertEqual(self.detail_http('POST', path, body), (200, completed))
        with Session(self.engine) as db:
            self.assertEqual((db.get(StockItem, rice.id).quantity, db.get(StockItem, rice.id).version), (78, 2))
        status, error = self.detail_http('POST', path, body | {'idempotency_key': 'piece-today-recook'})
        self.assertEqual((status, error['error']['code']), (409, 'SUGGESTION_ALREADY_COOKED'))

    async def test_three_days_piece_80_1_8_portions_saves_18_and_cooks_each_meal_once(self):
        from models import FamilyMember, StockItem, Unit
        from sqlalchemy import select
        self.db.add(FamilyMember(household_id=self.household_id, age_group='preschool', sort_order=2))
        self.db.commit()
        rows = self.stock_for('R019', 'R020', quantity=80)
        piece_id = self.db.scalar(select(Unit.id).where(Unit.code == 'piece'))
        rice = next(row for row in rows if row.unit_id == piece_id)
        slots = [(day, meal) for day in (1, 2, 3) for meal in ('breakfast', 'lunch', 'dinner')]
        self.selections = [self.selection(('R019', 'R020')[index % 2], day=day, meal=meal)
                           for index, (day, meal) in enumerate(slots)]
        plan = self.generate(kind='three_days', mode='no_fire')
        self.assertEqual((plan['status'], plan['planned_meals']), ('success', 9))
        total = next(use for use in plan['stock_usage_totals'] if use['stock_id'] == str(rice.id))
        self.assertEqual((total['quantity'], total['calculation_status']), (18, 'verified'))
        for index, item in enumerate(plan['meals'], 1):
            self.assertEqual(item['servings'], 1.8)
            detail = self.detail_for(item)
            current = next(use for use in detail['stock_uses'] if use['stock_id'] == str(rice.id))
            self.assertEqual((current['quantity'], current['stock_version'], current['calculation_status']),
                             (2, index, 'verified'))
            with Session(self.engine) as db:
                saved = MealProposalStore(db, self.household_id).get_suggestion(item['suggestion_id'])
                self.assertEqual(next(use for use in saved.stock_uses if use.stock_id == str(rice.id)).quantity, 2)
            status, completed = self.cook(item, key='piece-plan-' + str(index))
            self.assertEqual(status, 200, completed)
            updated = next(stock for stock in completed['updated_stocks'] if stock['stock_id'] == str(rice.id))
            self.assertEqual(updated['quantity'], 80 - 2 * index)
        with Session(self.engine) as db:
            self.assertEqual((db.get(StockItem, rice.id).quantity, db.get(StockItem, rice.id).version), (62, 10))

    async def test_three_days_detail_is_one_meal_and_second_cook_tracks_expected_version(self):
        self.stock_for('R019', quantity=9)
        self.selections = [self.selection('R019', day=1, meal=m) for m in ('breakfast', 'lunch')]
        plan = self.generate(kind='three_days', mode='no_fire')
        first, second = plan['meals']
        status, detail = self.detail_http('GET', f"/v1/recipes/{first['recipe_id']}?suggestion_id={first['suggestion_id']}")
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail['suggestion']['kind'], 'three_days')
        self.assertEqual(detail['suggestion']['mode'], plan['mode'])
        with Session(self.engine) as db:
            saved = MealProposalStore(db, self.household_id).get_suggestion(first['suggestion_id'])
            expected = {u.stock_id: u.quantity for u in saved.stock_uses}
        self.assertEqual({u['stock_id']: u['quantity'] for u in detail['suggestion']['stock_uses']}, expected)
        total = {u['stock_id']: u['quantity'] for u in plan['stock_usage_totals']}
        self.assertTrue(any(total[sid] > qty for sid, qty in expected.items()))
        body = self.complete_body(detail['suggestion'], key='plan-meal-one')
        self.assertEqual(self.detail_http('POST', f"/v1/recipes/{first['recipe_id']}/complete", body)[0], 200)
        status, second_detail = self.detail_http('GET', f"/v1/recipes/{second['recipe_id']}?suggestion_id={second['suggestion_id']}")
        self.assertEqual(status, 200)
        body = self.complete_body(second_detail['suggestion'], key='plan-meal-two')
        status, error = self.detail_http('POST', f"/v1/recipes/{second['recipe_id']}/complete", body)
        self.assertEqual(status, 200, error)
        with Session(self.engine) as db:
            from models import MealPlanStockUse
            from sqlalchemy import select
            uses = db.scalars(select(MealPlanStockUse).where(MealPlanStockUse.meal_plan_item_id == int(second['suggestion_id']))).all()
            self.assertTrue(all(use.stock_version == 1 and use.expected_stock_version == 2 for use in uses))

    async def test_household_separation_master_context_and_expiry_after_replacement(self):
        from services.account_repository import SqlAccountRepository
        from uuid import uuid4
        from sqlalchemy import delete
        from models import Household
        self.stock_for('R019')
        self.selections = [self.selection('R019')]
        item = self.generate()['suggestions'][0]
        uid = 'detail-other-' + uuid4().hex
        with Session(self.engine) as db:
            other, _ = SqlAccountRepository(db).create_if_absent(uid, None)
        try:
            path = f"/v1/recipes/{item['recipe_id']}?suggestion_id={item['suggestion_id']}"
            self.assertEqual(self.detail_http('GET', path, uid=uid)[0], 404)
            self.assertEqual(self.detail_http('GET', f"/v1/recipes/{item['recipe_id']}", uid=uid)[0], 200)
            status, detail = self.detail_http('GET', path)
            body = self.complete_body(detail['suggestion'], key='retained-cooked-history')
            self.assertEqual(self.detail_http('POST', f"/v1/recipes/{item['recipe_id']}/complete", body)[0], 200)
            self.generate()
            status, error = self.detail_http('GET', path)
            self.assertEqual((status, error['error']['code']), (409, 'SUGGESTION_EXPIRED'))
            self.assertEqual(self.detail_http('POST', f"/v1/recipes/{item['recipe_id']}/complete", body)[0], 200)
        finally:
            with Session(self.engine) as db:
                db.execute(delete(Household).where(Household.id == other.household_id))
                db.commit()

    def recipe_path(self, item):
        return f"/v1/recipes/{item['recipe_id']}?suggestion_id={item['suggestion_id']}"

    def detail_for(self, item):
        status, detail = self.detail_http('GET', self.recipe_path(item))
        self.assertEqual(status, 200, detail)
        return detail['suggestion']

    def cook(self, item, *, key):
        return self.detail_http('POST', f"/v1/recipes/{item['recipe_id']}/complete",
                                self.complete_body(self.detail_for(item), key=key))

    async def test_reverse_order_keeps_original_versions_and_replay_result(self):
        self.stock_for('R019', quantity=20)
        self.selections = [self.selection('R019', day=day, meal='dinner') for day in (1, 2, 3)]
        plan = self.generate(kind='three_days', mode='no_fire')
        meals = plan['meals']
        last = meals[-1]
        original = self.detail_for(last)
        body = self.complete_body(original, key='reverse-last')
        target = f"/v1/recipes/{last['recipe_id']}/complete"
        status, first_result = self.detail_http('POST', target, body)
        self.assertEqual(status, 200, first_result)
        for sequence, item in enumerate(reversed(meals[:-1]), 2):
            detail = self.detail_for(item)
            self.assertTrue(all(use['stock_version'] == sequence for use in detail['stock_uses']))
            self.assertEqual(detail['cooking_water_ml'], item['cooking_water_ml'])
            status, result = self.cook(item, key='reverse-' + str(sequence))
            self.assertEqual(status, 200, result)
        self.assertEqual(self.detail_http('POST', target, body), (200, first_result))
        new_key = body | {'idempotency_key': 'cannot-recook-last'}
        status, error = self.detail_http('POST', target, new_key)
        self.assertEqual((status, error['error']['code']), (409, 'SUGGESTION_ALREADY_COOKED'))
        from sqlalchemy import select
        from models import MealPlanStockUse
        with Session(self.engine) as db:
            versions = db.scalars(select(MealPlanStockUse.stock_version).where(
                MealPlanStockUse.meal_plan_item_id.in_([int(item['suggestion_id']) for item in meals]))).all()
            self.assertEqual(set(versions), {1})

    async def test_manual_edit_and_other_plan_cook_remain_409(self):
        from models import StockItem
        self.stock_for('R019', quantity=20)
        self.selections = [self.selection('R019', day=1, meal='breakfast')]
        meal = self.generate(kind='three_days', mode='no_fire')['meals'][0]
        self.selections = [self.selection('R019')]
        today = self.generate()['suggestions'][0]
        status, result = self.cook(today, key='different-plan')
        self.assertEqual(status, 200, result)
        status, error = self.cook(meal, key='external-plan-conflict')
        self.assertEqual((status, error['error']['code']), (409, 'STOCK_CONFLICT'))
        self.selections = [self.selection('R019', day=1, meal='dinner')]
        meal = self.generate(kind='three_days', mode='no_fire')['meals'][0]
        detail = self.detail_for(meal)
        with Session(self.engine) as db:
            stock = db.get(StockItem, int(detail['stock_uses'][0]['stock_id']))
            stock.version += 1
            db.commit()
        status, error = self.cook(meal, key='manual-conflict')
        self.assertEqual((status, error['error']['code']), (409, 'STOCK_CONFLICT'))

    async def test_legacy_null_snapshot_and_expected_version_are_not_fabricated(self):
        from models import MealPlanItem, MealPlanStockUse
        from sqlalchemy import null, update
        self.stock_for('R019')
        self.selections = [self.selection('R019')]
        item = self.generate()['suggestions'][0]
        with Session(self.engine) as db:
            db.execute(update(MealPlanItem).where(MealPlanItem.id == int(item['suggestion_id']))
                       .values(calculation_snapshot=null()))
            db.execute(update(MealPlanStockUse).where(MealPlanStockUse.meal_plan_item_id == int(item['suggestion_id']))
                       .values(expected_stock_version=None))
            db.commit()
        context = self.detail_for(item)
        for field in ('member_ids', 'additional_ingredients', 'shortages', 'cooking_water_ml'):
            self.assertIsNone(context[field])
        self.assertIn('保存されていません', context['snapshot_notice'])
        self.assertEqual(context['stock_uses'], item['stock_uses'])
        self.assertEqual(self.cook(item, key='legacy-cook')[0], 200)

    async def test_additional_and_shortage_snapshot_survive_master_changes(self):
        from models import Recipe
        rows = self.stock_for('R019')
        self.db.delete(rows[-1])
        self.db.commit()
        self.selections = [self.selection('R019')]
        item = self.generate()['suggestions'][0]
        context = self.detail_for(item)
        self.assertEqual(context['additional_ingredients'], item['additional_ingredients'])
        self.assertTrue(context['shortages'])
        self.assertGreater(context['shortages'][0]['missing_quantity'], 0)
        with Session(self.engine) as db:
            recipe = db.get(Recipe, int(item['recipe_id']))
            original = (recipe.cooking_water_ml, recipe.uses_cooking_water)
            recipe.cooking_water_ml, recipe.uses_cooking_water = 99, True
            db.commit()
        try:
            changed = self.detail_for(item)
            self.assertEqual(changed['cooking_water_ml'], context['cooking_water_ml'])
            self.assertEqual(changed['shortages'], context['shortages'])
        finally:
            with Session(self.engine) as db:
                recipe = db.get(Recipe, int(item['recipe_id']))
                recipe.cooking_water_ml, recipe.uses_cooking_water = original
                db.commit()

    async def test_unknown_quantity_and_fractional_water_keep_nullable_numeric_types(self):
        from models import MealPlanItem
        from sqlalchemy import update
        rows = self.stock_for('R019')
        rows[-1].quantity_type, rows[-1].quantity = 'bulk', None
        rows[-1].remaining_level, rows[-1].unit_id = 'full', None
        self.db.commit()
        self.selections = [self.selection('R019')]
        item = self.generate()['suggestions'][0]
        context = self.detail_for(item)
        unknown = [shortage for shortage in context['shortages'] if shortage['calculation_status'] == 'unknown']
        self.assertTrue(unknown)
        self.assertIsNone(unknown[0]['missing_quantity'])
        self.assertEqual(context['additional_ingredients'], item['additional_ingredients'])
        with Session(self.engine) as db:
            row = db.get(MealPlanItem, int(item['suggestion_id']))
            snapshot = dict(row.calculation_snapshot)
            snapshot['cooking_water_ml'] = '0.3333333333333333333333333333'
            db.execute(update(MealPlanItem).where(MealPlanItem.id == row.id).values(calculation_snapshot=snapshot))
            db.commit()
        context = self.detail_for(item)
        self.assertIsInstance(context['cooking_water_ml'], float)
        self.assertAlmostEqual(context['cooking_water_ml'], 1 / 3)

    async def test_parallel_recooking_is_rejected_without_double_deduction(self):
        from concurrent.futures import ThreadPoolExecutor
        from sqlalchemy import func, select
        from models import CookLog, StockItem
        self.stock_for('R019', quantity=9)
        self.selections = [self.selection('R019', day=1, meal='breakfast')]
        item = self.generate(kind='three_days', mode='no_fire')['meals'][0]
        detail = self.detail_for(item)
        path = f"/v1/recipes/{item['recipe_id']}/complete"
        bodies = [self.complete_body(detail, key='parallel-detail-' + str(i)) for i in (1, 2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda body: self.detail_http('POST', path, body), bodies))
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        rejected = next(body for status, body in results if status == 409)
        self.assertEqual(rejected['error']['code'], 'SUGGESTION_ALREADY_COOKED')
        with Session(self.engine) as db:
            count = db.scalar(select(func.count()).select_from(CookLog).where(CookLog.suggestion_id == int(item['suggestion_id'])))
            self.assertEqual(count, 1)
            self.assertTrue(all(db.get(StockItem, int(use['stock_id'])).version == 2 for use in detail['stock_uses']))

    async def test_generated_fractional_water_matches_per_meal_detail_without_ceil(self):
        from models import Recipe
        self.stock_for('R019', quantity=9)
        recipe_id = int(self.selection('R019')['recipe_id'])
        with Session(self.engine) as db:
            recipe = db.get(Recipe, recipe_id)
            before = (recipe.servings, recipe.cooking_water_ml, recipe.uses_cooking_water)
            recipe.servings, recipe.cooking_water_ml, recipe.uses_cooking_water = 3, 1, True
            db.commit()
        try:
            self.selections = [self.selection('R019', day=1, meal=meal) for meal in ('breakfast', 'dinner')]
            result = self.generate(kind='three_days')
            self.assertEqual(result['water']['cooking_required_ml'], 1)
            for meal in result['meals']:
                context = self.detail_for(meal)
                self.assertEqual(context['cooking_water_ml'], meal['cooking_water_ml'])
                self.assertAlmostEqual(context['cooking_water_ml'], 1 / 3)
        finally:
            with Session(self.engine) as db:
                recipe = db.get(Recipe, recipe_id)
                recipe.servings, recipe.cooking_water_ml, recipe.uses_cooking_water = before
                db.commit()
