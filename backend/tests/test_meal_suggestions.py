"""Public HTTP contract; Firebase and the generation service are mocked."""

import importlib
import json
import os
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth

from core import auth
from core.errors import ApiException

with mock.patch.dict(os.environ, {
    'DATABASE_URL': os.getenv('DATABASE_URL') or 'postgresql://unused@localhost/unused',
    'REDIS_URL': 'redis://localhost:6379/0',
}):
    main = importlib.import_module('main')
    from routers import meal_suggestions
    from schemas.meal_suggestions import TodayMealResponse
    from services.meal_suggestions_service import MealSuggestionsService


def public_body():
    return {'status': 'not_found', 'suggestions': [], 'member_count': 2,
            'water': {'reference_period_days': 3, 'reference_required_ml': 18000,
                      'stock_available_ml': None, 'stock_known_ml': 6000, 'shortage_ml': None,
                      'calculation_status': 'partial', 'message': 'ストックの水容量を確認してください'},
            'message': '条件に合うレシピが見つかりませんでした'}


def water_projection_result(known_sources):
    from services.meal_proposal_integration import IntegratedMealProposal, WaterCalculation

    slots = [SimpleNamespace(day=day, meal=meal, reason_code='NO_SELECTION')
             for day in (1, 2, 3) for meal in ('breakfast', 'lunch', 'dinner')]
    return IntegratedMealProposal(
        raw_agent={}, domain_status='verified', member_count=2,
        saved=SimpleNamespace(status='not_found', plan_id='701', mode='normal', items=[], unfilled_slots=slots),
        water=(WaterCalculation(
            reference_ml=Decimal('18000'), stock_ml=None, reference_shortage_ml=None,
            cooking_water_ml=Decimal('0'), cooking_shortage_ml=None,
            known_ml=Decimal('6000') if known_sources else Decimal('0'), known_sources=known_sources,
        ),),
    )


class TodayWaterMessageTests(unittest.TestCase):
    def test_unknown_water_capacity_message(self):
        from services.meal_suggestions_service import build_today_response

        for known_sources, status in ((1, 'partial'), (0, 'unknown')):
            with self.subTest(status=status):
                water = build_today_response(water_projection_result(known_sources)).water
                self.assertEqual(water.calculation_status, status)
                self.assertEqual(water.message, 'ストックの水容量を確認してください')


class MealSuggestionsHttpTests(unittest.TestCase):
    def setUp(self):
        self.service = mock.Mock()
        self.service.generate = mock.AsyncMock(return_value=TodayMealResponse.model_validate_json(json.dumps(public_body())))
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        p = mock.patch.dict(main.app.dependency_overrides, {
            meal_suggestions.get_meal_suggestions_service: lambda: self.service,
        })
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(auth, 'verify_token', return_value={'uid': 'http-test-user'})
        self.verify = p.start()
        self.addCleanup(p.stop)
        self.headers = {'Authorization': 'Bearer synthetic-test-token'}

    def test_real_main_route_and_default_maximum(self):
        response = self.client.post('/v1/meal-suggestions', headers=self.headers, json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), public_body())
        user = self.service.generate.call_args.args[0]
        self.assertEqual(user.uid, 'http-test-user')
        self.assertEqual(self.service.generate.call_args.kwargs, {'max_results': 3})
        self.assertIn('/v1/meal-suggestions', self.client.get('/openapi.json').json()['paths'])

    def test_request_boundaries_and_no_client_household_claims(self):
        for count in (1, 2, 3):
            with self.subTest(valid=count):
                response = self.client.post('/v1/meal-suggestions', headers=self.headers, json={'max_results': count})
                self.assertEqual(response.status_code, 200)
        for body in ({'max_results': 0}, {'max_results': 4}, {'max_results': None},
                     {'max_results': True}, {'max_results': '1'}, {'max_results': 1.0},
                     {'household_id': '123'}, {'mode': 'normal'}):
            with self.subTest(body=body):
                self.service.generate.reset_mock()
                response = self.client.post('/v1/meal-suggestions', headers=self.headers, json=body)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()['error']['code'], 'VALIDATION_ERROR')
                self.assertTrue(response.json()['error']['details'])
                self.service.generate.assert_not_called()

    def test_authentication_is_required_and_service_outage_is_separate(self):
        self.assertEqual(self.client.post('/v1/meal-suggestions', json={}).status_code, 401)
        self.verify.side_effect = ValueError('synthetic secret')
        response = self.client.post('/v1/meal-suggestions', headers=self.headers, json={})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('synthetic secret', response.text)
        self.verify.side_effect = firebase_auth.CertificateFetchError('synthetic secret', ValueError('synthetic'))
        response = self.client.post('/v1/meal-suggestions', headers=self.headers, json={})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['error']['code'], 'AUTH_SERVICE_UNAVAILABLE')
        self.service.generate.assert_not_called()

    def test_common_errors_keep_status_and_do_not_expose_internal_exceptions(self):
        for status, code in ((404, 'ACCOUNT_NOT_INITIALIZED'), (409, 'FAMILY_NOT_CONFIGURED'),
                             (429, 'RECIPE_LIMIT_EXCEEDED'), (429, 'RECIPE_SLOT_BUSY'),
                             (409, 'RECIPE_RESERVATION_EXPIRED'), (502, 'AI_OUTPUT_INVALID'),
                             (503, 'AI_SERVICE_UNAVAILABLE'), (504, 'AI_SERVICE_UNAVAILABLE')):
            with self.subTest(code=code):
                self.service.generate.side_effect = ApiException(status, code, '定型案内')
                response = self.client.post('/v1/meal-suggestions', headers=self.headers, json={})
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), {'error': {'code': code, 'message': '定型案内', 'details': []}})
        self.service.generate.side_effect = RuntimeError('synthetic-sql-parameter')
        response = self.client.post('/v1/meal-suggestions', headers=self.headers, json={})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('synthetic-sql-parameter', response.text)


class UsageAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_agent_fails_closed_before_reservation_or_generation(self):
        from core.auth import CurrentUser
        integration = mock.Mock()
        integration.generate = mock.AsyncMock()
        service = MealSuggestionsService(integration=integration)
        with mock.patch.dict(os.environ, {'MEAL_AGENT_ENABLED': '0'}), self.assertRaises(ApiException) as caught:
            await service.generate(CurrentUser('test-user', None), max_results=3)
        self.assertEqual((caught.exception.status_code, caught.exception.code), (503, 'AI_SERVICE_UNAVAILABLE'))
        integration.generate.assert_not_called()


class TodaySchemaTests(unittest.TestCase):
    def test_openapi_uses_numeric_amounts_and_preserves_nullable_required_keys(self):
        from schemas.meal_suggestions import MealWater, SuggestedMeal, SuggestedStockUse
        props = SuggestedMeal.model_json_schema(mode='serialization')['properties']
        self.assertEqual(props['servings']['type'], 'number')
        schema = MealWater.model_json_schema(mode='serialization')
        self.assertEqual(schema['properties']['stock_known_ml']['type'], 'number')
        self.assertEqual({v['type'] for v in schema['properties']['stock_available_ml']['anyOf']}, {'number', 'null'})
        stock_schema = SuggestedStockUse.model_json_schema(mode='serialization')
        self.assertTrue({'quantity', 'unit_code', 'expires_on', 'expiry_precision'} <= set(stock_schema['required']))

    def test_today_meals_and_alternatives_require_three_nonnegative_age_counts(self):
        from decimal import Decimal
        from pydantic import ValidationError
        from schemas.meal_suggestions import SuggestedMeal, SuggestedAlternative

        main_counts = {'adult': 1, 'elementary': 0, 'preschool': 1}
        alt_counts = {'adult': 0, 'elementary': 1, 'preschool': 0}
        alternative = dict(
            member_ids=['402'], display_reason='苦手な人はこちら',
            recipe_id='902', recipe_name='料理B', servings=Decimal('0.8'),
            age_group_counts=alt_counts,
        )
        body = dict(
            suggestion_id='801', recipe_id='901', recipe_name='料理A',
            servings=Decimal('1.8'), age_group_counts=main_counts,
            cooking_minutes=10, reason='在庫を活用', nutrition_groups=['staple'],
            no_fire=True, no_cooking_water=True, stock_uses=[],
            additional_ingredients=[], alternatives=[alternative],
        )
        meal = SuggestedMeal.model_validate(body)
        self.assertEqual(meal.age_group_counts.model_dump(), main_counts)
        self.assertEqual(meal.alternatives[0].age_group_counts.model_dump(), alt_counts)
        serialized = json.loads(meal.model_dump_json())
        self.assertEqual(serialized['age_group_counts'], main_counts)
        self.assertEqual(serialized['alternatives'][0]['age_group_counts'], alt_counts)
        self.assertEqual(serialized['servings'], 1.8)
        self.assertEqual(serialized['alternatives'][0]['servings'], 0.8)

        invalid_counts = [
            None,
            {'adult': 1, 'elementary': 0},
            {'adult': -1, 'elementary': 0, 'preschool': 1},
            {'adult': 1, 'elementary': 0, 'preschool': 1, 'infant': 1},
        ]
        for schema, valid_body in ((SuggestedMeal, body), (SuggestedAlternative, alternative)):
            missing = {key: value for key, value in valid_body.items() if key != 'age_group_counts'}
            with self.subTest(schema=schema.__name__, missing=True), self.assertRaises(ValidationError):
                schema.model_validate(missing)
            for counts in invalid_counts:
                with self.subTest(schema=schema.__name__, counts=counts), self.assertRaises(ValidationError):
                    schema.model_validate(valid_body | {'age_group_counts': counts})

    def test_cooking_water_rounds_up_once_after_candidate_total(self):
        from decimal import Decimal
        from types import SimpleNamespace
        from services.meal_proposal_integration import _water
        candidate = SimpleNamespace(cooking_water_ml=Decimal('0.6'))  # e.g. main 0.3 + alternative 0.3
        today = _water([], (candidate,), {'kind': 'today', 'members': [{}]})
        self.assertEqual(today[0].cooking_water_ml, Decimal('1'))
        plan = _water([], (candidate, candidate), {'kind': 'three_days', 'members': [{}]})
        self.assertEqual(plan[0].cooking_water_ml, Decimal('2'))
        zero = _water([], (), {'kind': 'today', 'members': [{}]})
        self.assertEqual(zero[0].cooking_water_ml, Decimal('0'))


class PublicGenerationBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from tests.test_meal_agent import ENV
        patch = mock.patch.dict(os.environ, ENV)
        patch.start()
        self.addCleanup(patch.stop)
        self.integration = mock.Mock()
        self.integration.generate = mock.AsyncMock()
        async def test_usage_runner(user, operation):
            return await operation()
        self.service = MealSuggestionsService(integration=self.integration, usage_runner=test_usage_runner)
        patch = mock.patch.object(self.service, '_require_family')
        patch.start()
        self.addCleanup(patch.stop)
        from core.auth import CurrentUser
        self.user = CurrentUser('synthetic-user', None)

    async def test_usage_denial_prevents_generation(self):
        async def deny(user, operation):
            raise ApiException(429, 'RECIPE_SLOT_BUSY', '処理中です')
        self.service.usage_runner = deny
        with self.assertRaises(ApiException) as caught:
            await self.service.generate(self.user)
        self.assertEqual(caught.exception.code, 'RECIPE_SLOT_BUSY')
        self.integration.generate.assert_not_called()

    async def test_completed_result_after_common_deadline_is_not_adopted(self):
        from types import SimpleNamespace
        async def expired(*args, **kwargs):
            deadline = kwargs['parent_deadline']
            deadline.ends_at = deadline._clock() - 1
            return SimpleNamespace(presentation=TodayMealResponse.model_validate_json(json.dumps(public_body())))
        self.integration.generate.side_effect = expired
        with self.assertRaises(ApiException) as caught:
            await self.service.generate(self.user)
        self.assertEqual((caught.exception.status_code, caught.exception.code), (504, 'AI_SERVICE_UNAVAILABLE'))

    async def test_upstream_errors_are_mapped_without_raw_details(self):
        from services.mastra_client import MastraResponseError, MastraConnectionError, MastraTimeoutError
        for error, expected in ((MastraResponseError('synthetic-private'), (502, 'AI_OUTPUT_INVALID')),
                                (MastraConnectionError('synthetic-private'), (503, 'AI_SERVICE_UNAVAILABLE')),
                                (MastraTimeoutError('synthetic-private'), (504, 'AI_SERVICE_UNAVAILABLE'))):
            with self.subTest(expected=expected):
                self.integration.generate.side_effect = error
                with self.assertRaises(ApiException) as caught:
                    await self.service.generate(self.user)
                self.assertEqual((caught.exception.status_code, caught.exception.code), expected)
                self.assertNotIn('synthetic-private', caught.exception.message)

    async def test_fixed_502_diagnostics_for_today_and_three_days(self):
        from services.mastra_client import MastraResponseError
        import logging
        logger = logging.getLogger('services.meal_suggestions_service')

        for kind, operation in (
            ('today', lambda: self.service.generate(self.user)),
            ('three_days', lambda: self.service.generate_plan(self.user, mode='normal')),
        ):
            error = MastraResponseError('PRIVATE_MODEL_DETAIL')
            error.request_id = '00000000-0000-4000-8000-000000000001'
            error.stage = 'mastra_response'
            error.internal_code = 'MASTRA_RESPONSE_ERROR'
            self.integration.generate.side_effect = error
            with mock.patch.object(logger, 'disabled', False):
                with self.assertLogs('services.meal_suggestions_service', level='WARNING') as logs:
                    with self.assertRaises(ApiException) as caught:
                        await operation()
            self.assertEqual((caught.exception.status_code, caught.exception.code), (502, 'AI_OUTPUT_INVALID'))
            row = json.loads(logs.output[0].split(':', 2)[-1])
            self.assertEqual(row['event'], 'meal_suggestion_502')
            self.assertEqual(row['kind'], kind)
            self.assertEqual(row['stage'], 'mastra_response')
            self.assertEqual(row['request_id'], '00000000-0000-4000-8000-000000000001')
            self.assertEqual(row['reservation'], 'none')
            self.assertEqual(row['plan_saved'], False)
            self.assertNotIn('PRIVATE_MODEL_DETAIL', json.dumps(row))

    async def test_failure_metadata_is_independent_of_domain_warning(self):
        from types import SimpleNamespace
        import logging
        logger = logging.getLogger('services.meal_suggestions_service')
        cases = (
            ('domain_validation', 'COOKING_TIME_VIOLATION', False),
            ('domain_validation', 'EQUIPMENT_CONDITION_VIOLATION', False),
            ('domain_validation', 'ALTERNATIVE_RECIPIENT_MISMATCH', True),
            ('calculation', 'CALCULATION_POLICY_PENDING', False),
            ('persistence_validation', 'PERSISTENCE_REPRESENTATION_INVALID', False),
            ('public_projection', 'PUBLIC_PROJECTION_FAILED', False),
            ('unknown', 'UNKNOWN_FAILURE', False),
        )
        for kind in ('today', 'three_days'):
            for stage, code, logged in cases:
                result = SimpleNamespace(
                    presentation=None, saved=None, domain_status='validation_failed',
                    diagnostics=('PRIVATE_DIAGNOSTIC_BODY',), diagnostic_logged=logged,
                    request_id='00000000-0000-4000-8000-000000000001',
                )
                if stage != 'unknown':
                    result.failure_stage, result.failure_code = stage, code
                self.integration.generate.return_value = result
                operation = (self.service.generate(self.user) if kind == 'today' else
                             self.service.generate_plan(self.user, mode='normal'))
                with (self.subTest(kind=kind, stage=stage, code=code),
                      mock.patch.object(logger, 'disabled', False),
                      self.assertLogs(logger, level='WARNING') as logs,
                      self.assertRaises(ApiException) as caught):
                    await operation
                self.assertEqual((caught.exception.status_code, caught.exception.code), (502, 'AI_OUTPUT_INVALID'))
                row = json.loads(logs.output[0].split(':', 2)[-1])
                self.assertEqual((row['stage'], row['internal_code']), (stage, code))
                self.assertEqual(row['kind'], kind)
                self.assertEqual(row['request_id'], result.request_id)
                self.assertNotIn('PRIVATE_DIAGNOSTIC_BODY', json.dumps(row))

    async def test_domain_validation_502_keeps_fixed_diagnostic_and_state(self):
        import logging
        logger = logging.getLogger('services.meal_suggestions_service')
        error = ApiException(502, 'AI_OUTPUT_INVALID', '提案を確認できませんでした')
        error.request_id = '00000000-0000-4000-8000-000000000001'
        error.stage = 'domain_validation'
        error.internal_code = 'DOMAIN_VALIDATION_FAILED'
        error.diagnostic_logged = True
        error.plan_saved = False
        self.integration.generate.side_effect = error

        with mock.patch.object(logger, 'disabled', False):
            with self.assertLogs('services.meal_suggestions_service', level='WARNING') as logs:
                with self.assertRaises(ApiException) as caught:
                    await self.service.generate(self.user)

        self.assertEqual((caught.exception.status_code, caught.exception.code), (502, 'AI_OUTPUT_INVALID'))
        row = json.loads(logs.output[0].split(':', 2)[-1])
        self.assertEqual(row['event'], 'meal_suggestion_502')
        self.assertEqual(row['stage'], 'domain_validation')
        self.assertEqual(row['internal_code'], 'DOMAIN_VALIDATION_FAILED')
        self.assertEqual(row['reservation'], 'none')
        self.assertEqual(row['plan_saved'], False)

    async def test_cancel_propagates_and_cancels_the_shared_deadline(self):
        import asyncio
        from core.meal_deadline import MealWorkCancelled
        reached = asyncio.Event()
        captured = []
        async def wait(*args, **kwargs):
            captured.append(kwargs['parent_deadline'])
            reached.set()
            await asyncio.Event().wait()
        self.integration.generate.side_effect = wait
        task = asyncio.create_task(self.service.generate(self.user))
        await reached.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        with self.assertRaises(MealWorkCancelled):
            captured[0].check()

    async def test_internal_invalid_limit_does_not_generate_or_replace(self):
        from services.meal_proposal_integration import MealProposalService
        for count in (0, 4, True, '1', None):
            with self.subTest(count=count), mock.patch('services.meal_proposal_integration.MealAgentService') as agent:
                with self.assertRaises(ValueError):
                    await MealProposalService().generate(self.user, kind='today', mode='normal', max_results=count)
                agent.assert_not_called()
