"""Disposable PostgreSQL + official recipes: saved package use -> detail -> cook.

Only AI/Firebase are synthetic; real HTTP detail/cook, quota, stock/version and
persistence use existing production services. No external AI call.
"""

import os
import unittest

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import FamilyMember, MealPlanStockUse, MemberDislike, StockItem, Unit
from services import usage_service
from tests import test_meal_recipe_connection_db as fixtures


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable PostgreSQL')
class BagMealConnectionDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.MealRecipeConnectionDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.MealRecipeConnectionDatabaseTests.tearDownClass.__func__)
    asyncSetUp = fixtures.MealRecipeConnectionDatabaseTests.asyncSetUp
    asyncTearDown = fixtures.MealRecipeConnectionDatabaseTests.asyncTearDown
    selection = fixtures.MealRecipeConnectionDatabaseTests.selection
    stock_for = fixtures.MealRecipeConnectionDatabaseTests.stock_for
    water_stock = fixtures.MealRecipeConnectionDatabaseTests.water_stock
    stop_child = fixtures.MealRecipeConnectionDatabaseTests.stop_child
    detail_http = fixtures.MealRecipeConnectionDatabaseTests.detail_http
    generate = fixtures.MealRecipeConnectionDatabaseTests.generate
    complete_body = fixtures.MealRecipeConnectionDatabaseTests.complete_body
    recipe_path = fixtures.MealRecipeConnectionDatabaseTests.recipe_path
    detail_for = fixtures.MealRecipeConnectionDatabaseTests.detail_for
    cook = fixtures.MealRecipeConnectionDatabaseTests.cook

    def quota(self):
        with Session(self.engine) as db:
            q = usage_service.get_quota(db, self.household_id, 'recipe')
            return q.used, q.reserved

    def stock_with_unit(self, rows, unit):
        return next(row for row in rows if self.db.get(Unit, row.unit_id).code == unit)

    def add_child(self):
        self.db.add(FamilyMember(household_id=self.household_id, age_group='elementary', sort_order=2))
        self.db.commit()

    async def test_today_bag_meal_80_1_8_portions_independent_candidates_saved_detail_and_cook(self):
        self.add_child()
        self.water_stock()
        for unit, code in (('bag', 'R026'), ('meal', 'R010')):
            with self.subTest(unit=unit):
                target = self.stock_with_unit(self.stock_for(code, quantity=80), unit)
                self.selections = [self.selection(code)] * 3
                before = self.quota()[0]
                items = self.generate()['suggestions']
                self.assertEqual(len(items), 3)
                self.assertEqual(self.quota(), (before + 1, 0))
                for item in items:
                    self.assertEqual(item['servings'], 1.8)
                    use = next(u for u in item['stock_uses'] if u['stock_id'] == str(target.id))
                    self.assertEqual((use['quantity'], use['unit_code'], use['calculation_status']), (2, unit, 'verified'))
                    self.assertEqual(self.detail_for(item)['stock_uses'], item['stock_uses'])
                    with Session(self.engine) as db:
                        saved = db.scalar(select(MealPlanStockUse).where(
                            MealPlanStockUse.meal_plan_item_id == int(item['suggestion_id']),
                            MealPlanStockUse.stock_item_id == target.id))
                        self.assertEqual(saved.quantity, 2)
                        self.assertEqual(db.get(StockItem, target.id).quantity, 80)
                item = items[0]
                body = self.complete_body(self.detail_for(item), key='today-' + unit)
                path = f"/v1/recipes/{item['recipe_id']}/complete"
                status, completed = self.detail_http('POST', path, body)
                self.assertEqual(status, 200, completed)
                self.assertEqual(self.detail_http('POST', path, body), (200, completed))
                with Session(self.engine) as db:
                    stock = db.get(StockItem, target.id)
                    self.assertEqual((stock.quantity, stock.version), (78, 2))
                status, error = self.detail_http('POST', path, body | {'idempotency_key': 'recook-' + unit})
                self.assertEqual((status, error['error']['code']), (409, 'SUGGESTION_ALREADY_COOKED'))

    async def test_three_days_bag_meal_18_packages_reverse_cooking_version_and_replay(self):
        self.add_child()
        self.water_stock()
        for unit, code in (('bag', 'R026'), ('meal', 'R010')):
            with self.subTest(unit=unit):
                target = self.stock_with_unit(self.stock_for(code, quantity=80), unit)
                self.selections = [self.selection(code, day=d, meal=m) for d in (1, 2, 3)
                                   for m in ('breakfast', 'lunch', 'dinner')]
                before = self.quota()[0]
                plan = self.generate(kind='three_days')
                self.assertEqual((plan['status'], plan['planned_meals']), ('success', 9))
                total = next(u for u in plan['stock_usage_totals'] if u['stock_id'] == str(target.id))
                self.assertEqual((total['quantity'], total['calculation_status']), (18, 'verified'))
                self.assertEqual(self.quota(), (before + 1, 0))
                replay = None
                for index, item in enumerate(reversed(plan['meals']), 1):
                    detail = self.detail_for(item)
                    use = next(u for u in detail['stock_uses'] if u['stock_id'] == str(target.id))
                    self.assertEqual((use['quantity'], use['stock_version']), (2, index))
                    with Session(self.engine) as db:
                        saved = db.scalar(select(MealPlanStockUse).where(
                            MealPlanStockUse.meal_plan_item_id == int(item['suggestion_id']),
                            MealPlanStockUse.stock_item_id == target.id))
                        self.assertEqual((saved.quantity, saved.stock_version), (2, 1))
                    body = self.complete_body(detail, key=f'plan-{unit}-{index}')
                    path = f"/v1/recipes/{item['recipe_id']}/complete"
                    status, completed = self.detail_http('POST', path, body)
                    self.assertEqual(status, 200, completed)
                    if replay is None:
                        replay = (path, body, completed)
                    with Session(self.engine) as db:
                        stock = db.get(StockItem, target.id)
                        self.assertEqual((stock.quantity, stock.version), (80 - 2 * index, index + 1))
                self.assertEqual(self.detail_http('POST', replay[0], replay[1]), (200, replay[2]))
                with Session(self.engine) as db:
                    stock = db.get(StockItem, target.id)
                    self.assertEqual((stock.quantity, stock.version), (62, 10))

    async def test_cereal_shared_bag_known_count_zero_and_unknown_bulk_one_confirmation(self):
        self.add_child()
        child = self.db.scalar(select(FamilyMember).where(FamilyMember.household_id == self.household_id,
                                                        FamilyMember.age_group == 'elementary'))
        self.db.add(FamilyMember(household_id=self.household_id, age_group='infant', sort_order=3))
        self.db.add(MemberDislike(family_member_id=child.id, kind='ingredient', name='牛乳', tag_code='milk'))
        self.db.commit()
        cereal = self.stock_with_unit(self.stock_for('R017', 'R018', quantity=9), 'bag')
        bag_unit = cereal.unit_id
        for kind in ('three_days', 'today'):
            for unknown in (False, True):
                with self.subTest(kind=kind, unknown=unknown):
                    cereal.quantity_type = 'bulk' if unknown else 'count'
                    cereal.quantity = None if unknown else 9
                    cereal.unit_id = None if unknown else bag_unit
                    cereal.remaining_level = 'full' if unknown else None
                    self.db.commit()
                    self.selections = [self.selection('R017', alternatives=[
                        {'recipe_id': str(self.recipe_ids['R018'])}],
                        **({'day': 1, 'meal': 'breakfast'} if kind == 'three_days' else {}))]
                    before = self.quota()[0]
                    response = self.generate(kind=kind)
                    item = response['suggestions' if kind == 'today' else 'meals'][0]
                    detail = self.detail_for(item)
                    use = next(u for u in detail['stock_uses'] if u['stock_id'] == str(cereal.id))
                    self.assertEqual(use['quantity'], None if unknown else 1)
                    self.assertEqual(use['calculation_status'], 'unknown' if unknown else 'verified')
                    warnings = [row for row in detail['additional_ingredients'] if row['name'] == 'シリアル']
                    self.assertEqual(len(warnings), 1 if unknown else 0)
                    cereal_shortages = [row for row in detail['shortages'] if row['name'] == 'シリアル']
                    self.assertEqual(len(cereal_shortages), 1 if unknown else 0)
                    if unknown:
                        self.assertIsNone(cereal_shortages[0]['missing_quantity'])
                    if kind == 'today':
                        public_warnings = [row for row in item['additional_ingredients'] if row['name'] == 'シリアル']
                    else:
                        public_warnings = [row for row in response['shortages'] if 'シリアル' in row['message']]
                    self.assertEqual(len(public_warnings), 1 if unknown else 0)
                    if unknown:
                        if kind == 'three_days':
                            self.assertEqual(public_warnings[0]['message'],
                                             '1日目 朝食: シリアルは量を確認し、調理後に残量を更新してください')
                        self.assertEqual(warnings[0]['quantity_text'], '量を確認し、調理後に残量を更新してください')
                    self.assertEqual(self.quota(), (before + 1, 0))
                    self.assertEqual(item['servings'], 1)
                    self.assertEqual(item['alternatives'][0]['servings'], 0.8)

    async def test_unknown_cereal_confirmation_is_kept_once_per_each_of_nine_meals(self):
        self.add_child()
        child = self.db.scalar(select(FamilyMember).where(FamilyMember.household_id == self.household_id,
                                                        FamilyMember.age_group == 'elementary'))
        self.db.add(MemberDislike(family_member_id=child.id, kind='ingredient', name='牛乳', tag_code='milk'))
        self.db.commit()
        cereal = self.stock_with_unit(self.stock_for('R017', 'R018', quantity=80), 'bag')
        cereal.quantity_type, cereal.quantity, cereal.unit_id, cereal.remaining_level = 'bulk', None, None, 'full'
        self.db.commit()
        self.selections = [self.selection('R017', day=day, meal=meal, alternatives=[
            {'recipe_id': str(self.recipe_ids['R018'])}])
            for day in (1, 2, 3) for meal in ('breakfast', 'lunch', 'dinner')]
        before = self.quota()[0]
        response = self.generate(kind='three_days')
        self.assertEqual((response['status'], response['planned_meals']), ('success', 9))
        warnings = [row for row in response['shortages'] if 'シリアル' in row['message']]
        self.assertEqual(len(warnings), 9)
        self.assertEqual(len({row['message'] for row in warnings}), 9)
        self.assertTrue(all(row['missing_quantity'] is None for row in warnings))
        for item in response['meals']:
            detail = self.detail_for(item)
            self.assertEqual(len([row for row in detail['additional_ingredients'] if row['name'] == 'シリアル']), 1)
            use = next(row for row in detail['stock_uses'] if row['stock_id'] == str(cereal.id))
            self.assertIsNone(use['quantity'])
        self.assertEqual(self.quota(), (before + 1, 0))
        with Session(self.engine) as db:
            current = db.get(StockItem, cereal.id)
            self.assertEqual((current.quantity, current.remaining_level, current.version), (None, 'full', 1))
