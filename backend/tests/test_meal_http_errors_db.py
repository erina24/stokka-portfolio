"""Public ASGI API -> real HTTP error peer + real quota/PostgreSQL transactions.

Only Firebase authentication is replaced. Existing official-seed fixtures provide
prior saved plans; no AI call, shared quota implementation or dev DB is replaced.
"""

import io
import json
import logging
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from core.auth import get_current_user
from core.logging_config import build_log_config, QuietStreamHandler, SafeApplicationFormatter
from core.meal_context import verify_context
from models import StockItem
from services import usage_service
from services.meal_proposal_storage import MealProposalStore
from services.meal_suggestions_service import MealSuggestionsService
from tests import test_meal_suggestions_db as fixtures
from tests.test_meal_agent import ENV
from tests.test_meal_http_errors import error_peer


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Requires disposable TEST_DATABASE_URL')
class PublicMealHttpErrorDatabaseTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.TodayPublicDatabaseTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.TodayPublicDatabaseTests.tearDownClass.__func__)
    asyncTearDown = fixtures.TodayPublicDatabaseTests.asyncTearDown
    selection = fixtures.TodayPublicDatabaseTests.selection
    stock_for = fixtures.TodayPublicDatabaseTests.stock_for
    water_stock = fixtures.TodayPublicDatabaseTests.water_stock
    generate_internal = fixtures.TodayPublicDatabaseTests.generate_internal

    async def asyncSetUp(self):
        await fixtures.TodayPublicDatabaseTests.asyncSetUp(self)
        self.public_service = MealSuggestionsService(integration=self.service)
        self.stocks = self.stock_for('R019')
        self.prior = {}
        self.prior['today'] = (await self.generate_internal()).saved.plan_id
        self.selections = [self.selection('R019', day=1, meal='breakfast')]
        self.prior['three_days'] = (await self.generate_internal(kind='three_days')).saved.plan_id

    def quota(self):
        with Session(self.engine) as db:
            return usage_service.get_quota(db, self.household_id, 'recipe')

    async def check_error(self, *, status, code, expected, log_env, kind, fail_log=False):
        from main import app
        from routers.meal_suggestions import get_meal_suggestions_service
        contexts = []
        def request_received(headers):
            context = verify_context(headers['X-Meal-Context'], key=ENV['MEAL_CONTEXT_SIGNING_KEY'])
            self.assertEqual(context.request_id, headers['X-Meal-Request-Id'])
            self.assertEqual(context.household_id, self.household_id)
            self.assertEqual((self.quota().used, self.quota().reserved), (0, 1))
            contexts.append(context)
        buffer = io.StringIO()
        handler = QuietStreamHandler(buffer)
        handler.setFormatter(SafeApplicationFormatter('%(message)s'))
        level = build_log_config(log_env)['loggers']['services']['level']
        handler.setLevel(level)
        logger = logging.getLogger('services.meal_suggestions_service')
        overrides = dict(app.dependency_overrides)
        app.dependency_overrides[get_current_user] = lambda: self.user
        app.dependency_overrides[get_meal_suggestions_service] = lambda: self.public_service
        try:
            with error_peer(status, body=json.dumps({'error': {'code': code, 'message': 'SYNTHETIC_PRIVATE'}, 'request_id': 'SYNTHETIC_PRIVATE', 'stage': 'SYNTHETIC_PRIVATE'}).encode(),
                            hook=request_received) as (url, calls), \
                    mock.patch.dict(os.environ, {'MASTRA_GENERATE_URL': url, 'LOG_ENV': log_env}), \
                    mock.patch.multiple(logger, handlers=[handler], level=getattr(logging, level),
                                        disabled=False, propagate=False):
                if fail_log:
                    def broken_sink(_message):
                        raise OSError('SYNTHETIC_PRIVATE')
                    buffer.write = broken_sink
                with TestClient(app) as client:
                    path = '/v1/meal-suggestions' if kind == 'today' else '/v1/meal-plans'
                    response = client.post(path, json={} if kind == 'today' else {'mode': 'normal'})
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(contexts), 1)
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(overrides)
            handler.close()
        self.assertEqual(response.status_code, expected)
        self.assertEqual(response.json()['error']['code'], 'AI_OUTPUT_INVALID' if expected == 502 else 'AI_SERVICE_UNAVAILABLE')
        self.assertNotIn(code, response.text)
        self.assertNotIn('SYNTHETIC_PRIVATE', response.text + buffer.getvalue())
        self.assertNotIn(self.uid, response.text + buffer.getvalue())
        self.assertNotIn(ENV['MASTRA_INTERNAL_TOKEN'], response.text + buffer.getvalue())
        self.assertEqual((self.quota().used, self.quota().reserved), (0, 0))
        with Session(self.engine) as db:
            for saved_kind, plan_id in self.prior.items():
                self.assertEqual(MealProposalStore(db, self.household_id)
                                 .get_latest(kind=saved_kind, mode='normal').plan_id, plan_id)
            for stock in self.stocks:
                row = db.get(StockItem, stock.id)
                self.assertEqual((row.quantity, row.version), (9, 1))
        logs = buffer.getvalue().splitlines()
        if expected == 502 and not fail_log:
            self.assertEqual(len(logs), 1)
            diagnostic = json.loads(logs[0])
            self.assertEqual(diagnostic, {
                'event': 'meal_suggestion_502', 'kind': kind, 'mode': 'normal', 'stage': 'mastra_response',
                'internal_code': code, 'request_id': contexts[0].request_id, 'reservation': 'released', 'plan_saved': False,
            })
        else:
            self.assertEqual(logs, [])

    async def test_today_and_three_days_classify_real_http_errors_without_charging_or_replacing(self):
        cases = (
            (502, 'PROPOSAL_TEXT_MISSING', 502), (502, 'TOOL_NOT_EXECUTED', 502),
            (502, 'SEARCH_RESPONSE_INVALID', 502), (504, 'GENERATION_TIMEOUT', 504),
            (502, 'SEARCH_TIMEOUT', 504), (502, 'GENERATION_TIMEOUT', 504),
            (502, 'FORMATTER_MODEL_ERROR', 503), (502, 'PROPOSAL_MODEL_ERROR', 503),
            (502, 'GENERATION_FAILED', 503), (502, 'SYNTHETIC_PRIVATE', 503),
            (503, 'PROPOSAL_TEXT_MISSING', 503), (401, 'PROPOSAL_TEXT_MISSING', 503),
        )
        for kind in ('today', 'three_days'):
            for log_env in ('development', 'production'):
                for status, code, expected in cases:
                    with self.subTest(kind=kind, log_env=log_env, upstream=status, code=code):
                        await self.check_error(status=status, code=code, expected=expected, log_env=log_env, kind=kind)

    async def test_failed_diagnostic_sink_does_not_break_release_or_public_error(self):
        for kind in ('today', 'three_days'):
            with self.subTest(kind=kind):
                await self.check_error(status=502, code='PROPOSAL_TEXT_MISSING', expected=502,
                                       log_env='development', kind=kind, fail_log=True)
