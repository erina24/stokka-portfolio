"""Three-day public contract: request/schema, HTTP wiring and safe errors."""

import json
import unittest
from decimal import Decimal
from unittest import mock

from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.test_meal_suggestions import main, water_projection_result
from core import auth
from core.errors import ApiException
from schemas.meal_plans import MealPlansRequest, ThreeDayMealResponse
from schemas.meal_suggestions import SuggestedAlternative
from routers import meal_plans


def plan_body():
    return dict(status='not_found', plan_id='701', mode='no_fire', requested_meals=9, planned_meals=0,
                member_count=2, meals=[], stock_usage_totals=[], shortages=[], baby_stocks=None,
                water=dict(reference_period_days=3, reference_required_ml=18000, stock_available_ml=None,
                           stock_known_ml=6000, shortage_ml=None, cooking_required_ml=0, cooking_known_ml=0,
                           calculation_status='partial', message='ストックの水容量を確認してください'),
                unfilled_slots=[dict(day=d, meal=m, reason_code='NO_SELECTION') for d in (1, 2, 3)
                                for m in ('breakfast', 'lunch', 'dinner')], message='候補なし')


def one_meal_plan_body(*, alternative=True):
    slots = [(d, m) for d in (1, 2, 3) for m in ('breakfast', 'lunch', 'dinner')]
    meal = dict(
        day=1, meal='breakfast', suggestion_id='801', recipe_id='901', recipe_name='料理A',
        servings=Decimal('1.8'), age_group_counts={'adult': 1, 'elementary': 1, 'preschool': 0},
        alternatives=[] if not alternative else [
            dict(member_ids=['402'], display_reason='苦手な人はこちら', recipe_id='902',
                 recipe_name='料理B', servings=Decimal('0.8'),
                 age_group_counts={'adult': 0, 'elementary': 1, 'preschool': 0}),
        ],
        nutrition_groups=['staple'], no_fire=True, no_cooking_water=True, cooking_water_ml=Decimal('0'),
    )
    return plan_body() | dict(
        status='partial', planned_meals=1, meals=[meal],
        unfilled_slots=[dict(day=day, meal=name, reason_code='NO_SELECTION')
                        for day, name in slots if (day, name) != (1, 'breakfast')],
        message='1食まで組めました',
    )


class MealPlansSchemaTests(unittest.TestCase):
    def test_request_requires_mode_and_accepts_only_integer_three_days(self):
        for mode in ('normal', 'no_fire', 'no_cooking_water'):
            self.assertEqual(MealPlansRequest.model_validate({'mode': mode}).days, 3)
            self.assertEqual(MealPlansRequest.model_validate({'mode': mode, 'days': 3}).mode, mode)
        for body in ({}, {'mode': None}, {'mode': 'unknown'}, {'mode': 1},
                     *({'mode': 'normal', 'days': v} for v in (None, True, '3', 3.0, 0, 7)),
                     {'mode': 'normal', 'household_id': '1'}):
            with self.subTest(body=body), self.assertRaises(ValidationError):
                MealPlansRequest.model_validate(body)

    def test_response_invariants_cover_nine_slots_and_distinguish_null(self):
        result = ThreeDayMealResponse.model_validate_json(json.dumps(plan_body()))
        self.assertIsNone(result.water.stock_available_ml)
        self.assertEqual(result.water.stock_known_ml, 6000)
        for changes in ({'status': 'success'}, {'planned_meals': 1}, {'unfilled_slots': []},
                        {'unfilled_slots': [plan_body()['unfilled_slots'][0]] * 9}, {'shortages': None}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                ThreeDayMealResponse.model_validate_json(json.dumps(plan_body() | changes))

    def test_three_day_meals_and_alternatives_require_three_nonnegative_age_counts(self):
        body = one_meal_plan_body()
        result = ThreeDayMealResponse.model_validate_json(json.dumps(body, default=float))
        meal = result.meals[0]
        self.assertEqual(meal.age_group_counts.model_dump(), {'adult': 1, 'elementary': 1, 'preschool': 0})
        self.assertEqual(meal.alternatives[0].age_group_counts.model_dump(),
                         {'adult': 0, 'elementary': 1, 'preschool': 0})

        invalid_bodies = [
            body | {'meals': [body['meals'][0] | {'age_group_counts': {'adult': 1, 'elementary': 1}}]},
            body | {'meals': [body['meals'][0] | {'age_group_counts': {'adult': -1, 'elementary': 1,
                                                                         'preschool': 0}}]},
            body | {'meals': [body['meals'][0] | {'age_group_counts': {'adult': 1, 'elementary': 1,
                                                                         'preschool': 0, 'infant': 1}}]},
            body | {'meals': [body['meals'][0] | {'alternatives': [
                {key: value for key, value in body['meals'][0]['alternatives'][0].items()
                 if key != 'age_group_counts'},
            ]}]},
        ]
        for invalid in invalid_bodies:
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                ThreeDayMealResponse.model_validate_json(json.dumps(invalid, default=float))

    def test_today_alternative_contract_requires_age_group_counts(self):
        body = {
            'member_ids': ['402'],
            'display_reason': '苦手な人はこちら',
            'recipe_id': '902',
            'recipe_name': '料理B',
            'servings': Decimal('0.8'),
        }
        counts = {'adult': 0, 'elementary': 1, 'preschool': 0}
        alternative = SuggestedAlternative.model_validate(
            body | {'age_group_counts': counts}
        )
        self.assertEqual(alternative.age_group_counts.model_dump(), counts)

        with self.assertRaises(ValidationError):
            SuggestedAlternative.model_validate(body)


class PlanWaterMessageTests(unittest.TestCase):
    def test_unknown_water_capacity_message(self):
        from services.meal_suggestions_service import build_three_day_response

        for known_sources, status in ((1, 'partial'), (0, 'unknown')):
            with self.subTest(status=status):
                water = build_three_day_response(water_projection_result(known_sources)).water
                self.assertEqual(water.calculation_status, status)
                self.assertEqual(water.message, 'ストックの水容量を確認してください')


class MealPlansHttpTests(unittest.TestCase):
    def setUp(self):
        self.service = mock.Mock()
        self.service.generate_plan = mock.AsyncMock(return_value=ThreeDayMealResponse.model_validate_json(json.dumps(plan_body())))
        patch = mock.patch.dict(main.app.dependency_overrides, {meal_plans.get_meal_suggestions_service: lambda: self.service})
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(auth, 'verify_token', return_value={'uid': 'synthetic-user'})
        patch.start()
        self.addCleanup(patch.stop)
        self.client = TestClient(main.app, raise_server_exceptions=True)
        self.addCleanup(self.client.close)
        self.headers = {'Authorization': 'Bearer synthetic-token'}

    def test_normal_main_app_post_and_openapi(self):
        response = self.client.post('/v1/meal-plans', headers=self.headers, json={'mode': 'no_fire'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), plan_body())
        self.assertEqual(self.service.generate_plan.call_args.kwargs, {'mode': 'no_fire'})
        paths = self.client.get('/openapi.json').json()['paths']
        self.assertIn('post', paths['/v1/meal-plans'])
        self.assertIn('post', paths['/v1/meal-suggestions'])
        self.assertIn('post', paths['/v1/recipes/{recipe_id}/complete'])

    def test_auth_validation_and_shared_errors(self):
        self.assertEqual(self.client.post('/v1/meal-plans', json={'mode': 'normal'}).status_code, 401)
        bad = self.client.post('/v1/meal-plans', headers=self.headers, json={'mode': 'normal', 'days': True})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()['error']['details'][0]['field'], 'days')
        self.service.generate_plan.assert_not_called()
        for status, code in ((404, 'ACCOUNT_NOT_INITIALIZED'), (409, 'FAMILY_NOT_CONFIGURED'),
                             (409, 'RECIPE_RESERVATION_EXPIRED'), (429, 'RECIPE_LIMIT_EXCEEDED'),
                             (429, 'RECIPE_SLOT_BUSY'), (502, 'AI_OUTPUT_INVALID'), (503, 'AI_SERVICE_UNAVAILABLE')):
            self.service.generate_plan.side_effect = ApiException(status, code, '定型案内')
            result = self.client.post('/v1/meal-plans', headers=self.headers, json={'mode': 'normal'})
            self.assertEqual((result.status_code, result.json()['error']['code']), (status, code))
        self.service.generate_plan.side_effect = RuntimeError('SYNTHETIC_PRIVATE_VALUE')
        result = self.client.post('/v1/meal-plans', headers=self.headers, json={'mode': 'normal'})
        self.assertEqual(result.status_code, 500)
        self.assertNotIn('PRIVATE', result.text)