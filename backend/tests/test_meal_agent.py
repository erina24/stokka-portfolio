"""Internal orchestration/HTTP contracts; no real Firebase, AI or database."""

import asyncio
from copy import deepcopy
import importlib
import json
import os
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from core.auth import CurrentUser
from core.errors import ApiException
from core.meal_context import issue_context, verify_context
from core.meal_deadline import MealDeadline, MealWorkCancelled
from services.mastra_client import MastraHttpClient, MastraHttpError, MastraResponseError, MastraTimeoutError
from schemas.recipe_search import RecipeSearchAlternative, RecipeSearchResult

with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused"}):
    from services.meal_agent import MealAgentService, MealAgentSettings, validate_result
    from services.meal_agent_scope import registry

ENV = {"MEAL_AGENT_ENABLED": "1", "MASTRA_GENERATE_URL": "http://mastra:4111/internal/v1/meal-proposals",
       "MASTRA_INTERNAL_TOKEN": "test-service-token", "MEAL_CONTEXT_SIGNING_KEY": "test-signing-key",
       "MEAL_TOTAL_TIMEOUT_SECONDS": "240", "MEAL_AGENT_TIMEOUT_SECONDS": "220"}
INPUT = {"kind": "today", "mode": "normal", "members": [], "stocks": [], "cooking_time_minutes": None}


def output(selections=None):
    formatted = {"selections": [] if selections is None else selections}
    stage = {"text": json.dumps(formatted), "finishReason": "stop"}
    return {"stage1": stage.copy(), "stage2": stage.copy(), "formatted": formatted,
            "readyForDomainValidation": True, "domainValidation": "pending"}


def search_result():
    return RecipeSearchResult(candidate_ids=[], recipes=[], alternative_relations=[])


class MealAgentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        patch = mock.patch.dict(os.environ, ENV)
        patch.start()
        self.addCleanup(patch.stop)
        self.service = MealAgentService()
        self.prepare = mock.patch.object(self.service, "_prepare", return_value=(SimpleNamespace(household_id=7), INPUT))
        self.prepare.start()
        self.addCleanup(self.prepare.stop)

    async def test_authenticated_context_header_and_empty_success_cleanup(self):
        tokens = []

        async def send(_client, payload, *, headers, deadline=None):
            self.assertEqual(payload, INPUT)
            self.assertNotIn("synthetic-user", json.dumps(payload))
            self.assertEqual(headers["Authorization"], "Bearer test-service-token")
            tokens.append(headers["X-Meal-Context"])
            context = verify_context(tokens[-1], key=ENV["MEAL_CONTEXT_SIGNING_KEY"])
            self.assertEqual(context.household_id, 7)
            self.assertEqual(headers["X-Meal-Request-Id"], context.request_id)
            registry.record(context, search_result())
            return output()

        with mock.patch.object(MastraHttpClient, "post_json_async", send):
            result = await self.service.generate(CurrentUser("synthetic-user", None), kind="today", mode="normal")
        self.assertEqual(result["formatted"], {"selections": []})
        from core.meal_context import ContextError
        with self.assertRaises(ContextError):
            registry.snapshot(verify_context(tokens[0], key=ENV["MEAL_CONTEXT_SIGNING_KEY"]))

    async def test_disabled_never_resolves_account_or_connects(self):
        for setting in ("", "0", "true"):
            with mock.patch.dict(os.environ, {"MEAL_AGENT_ENABLED": setting}), self.assertRaises(ApiException) as caught:
                await self.service.generate(CurrentUser("user", None), kind="today", mode="normal")
            self.assertEqual(caught.exception.code, "MEAL_AGENT_DISABLED")
        self.service._prepare.assert_not_called()

    async def test_total_deadline_and_cancellation_close_context(self):
        contexts, cancelled = [], []

        async def hanging(_client, payload, *, headers, deadline=None):
            contexts.append(verify_context(headers["X-Meal-Context"], key=ENV["MEAL_CONTEXT_SIGNING_KEY"]))
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(True)

        settings = MealAgentSettings(ENV["MASTRA_GENERATE_URL"], ENV["MASTRA_INTERNAL_TOKEN"],
                                    ENV["MEAL_CONTEXT_SIGNING_KEY"], 0.03, 1)
        with mock.patch.object(MealAgentSettings, "from_env", return_value=settings), \
                mock.patch.object(MastraHttpClient, "post_json_async", hanging):
            with self.assertRaises(TimeoutError):
                await self.service.generate(CurrentUser("user", None), kind="today", mode="normal")
        self.assertTrue(cancelled)
        from core.meal_context import ContextError
        with self.assertRaises(ContextError):
            registry.snapshot(contexts[0])

    async def test_task_cancellation_propagates_and_cleans_request(self):
        async def hang(*args, **kwargs):
            await asyncio.Event().wait()
        with mock.patch.object(MastraHttpClient, "post_json_async", hang):
            task = asyncio.create_task(self.service.generate(CurrentUser("user", None), kind="today", mode="normal"))
            await asyncio.sleep(0.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_synchronous_validation_over_deadline_is_never_success(self):
        async def send(_client, payload, *, headers, **kwargs):
            context = verify_context(headers["X-Meal-Context"], key=ENV["MEAL_CONTEXT_SIGNING_KEY"])
            registry.record(context, search_result())
            return output()

        original = validate_result

        def delayed(*args, **kwargs):
            time.sleep(0.06)
            return original(*args, **kwargs)

        settings = MealAgentSettings(ENV["MASTRA_GENERATE_URL"], ENV["MASTRA_INTERNAL_TOKEN"],
                                    ENV["MEAL_CONTEXT_SIGNING_KEY"], 0.03, 1)
        with mock.patch.object(MealAgentSettings, "from_env", return_value=settings), \
                mock.patch.object(MastraHttpClient, "post_json_async", send), \
                mock.patch("services.meal_agent.validate_result", delayed), self.assertRaises(TimeoutError):
            await self.service.generate(CurrentUser("user", None), kind="today", mode="normal")

    async def test_client_total_timeout_includes_slow_body_and_cancels_read(self):
        import httpx2

        async def slow(*args, **kwargs):
            await asyncio.Event().wait()

        client = MastraHttpClient("http://test/service", timeout_seconds=0.02, max_response_bytes=1000)
        with mock.patch.object(httpx2.AsyncClient, "send", side_effect=slow), self.assertRaises(MastraTimeoutError):
            await client.post_json_async({})

    async def test_async_transport_invalid_responses_and_redirects_are_not_success(self):
        import httpx2

        transport_client = httpx2.AsyncClient
        cases = [(200, {"content-type": "text/html"}, b'{}', MastraResponseError),
                 (200, {"content-type": "application/json"}, b'{"x":1,"x":2}', MastraResponseError),
                 (200, {"content-type": "application/json"}, b'[]', MastraResponseError),
                 (200, {"content-type": "application/json", "content-length": "2000"}, b'{}', MastraResponseError),
                 (200, {"content-type": "application/json"}, b'{"x":"' + b'a' * 1100 + b'"}', MastraResponseError),
                 (302, {"location": "http://untrusted"}, b'private upstream body', MastraHttpError),
                 (503, {}, b'private upstream body', MastraHttpError)]
        for status, headers, body, expected in cases:
            async def reply(request):
                return httpx2.Response(status, headers=headers, content=body)
            peer = transport_client(transport=httpx2.MockTransport(reply))
            with self.subTest(status=status, headers=headers), \
                    mock.patch.object(httpx2, "AsyncClient", return_value=peer), self.assertRaises(expected) as caught:
                await MastraHttpClient("http://test/service", timeout_seconds=1, max_response_bytes=1000).post_json_async({})
            self.assertNotIn("private", str(caught.exception))

    async def test_async_transport_cancellation_closes_stream(self):
        import httpx2

        closed = []
        started = asyncio.Event()

        class SlowStream(httpx2.AsyncByteStream):
            async def __aiter__(self):
                started.set()
                yield b'{'
                await asyncio.Event().wait()

            async def aclose(self):
                closed.append(True)

        async def reply(request):
            return httpx2.Response(200, headers={"content-type": "application/json"}, stream=SlowStream())

        peer = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
        with mock.patch.object(httpx2, "AsyncClient", return_value=peer):
            task = asyncio.create_task(MastraHttpClient("http://test/service", timeout_seconds=1,
                                                       max_response_bytes=1000).post_json_async({}))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(closed)

    async def test_json_validation_finishing_after_http_deadline_is_rejected(self):
        import httpx2
        import services.mastra_client as transport

        async def reply(request):
            return httpx2.Response(200, headers={"content-type": "application/json"}, content=b'{"finished":true}')

        peer = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
        original = transport._check_json_value

        def delayed(value):
            if isinstance(value, dict) and "finished" in value:
                time.sleep(0.04)
            return original(value)

        with mock.patch.object(httpx2, "AsyncClient", return_value=peer), \
                mock.patch.object(transport, "_check_json_value", delayed), self.assertRaises(MastraTimeoutError):
            await MastraHttpClient("http://test/service", timeout_seconds=0.02, max_response_bytes=1000).post_json_async({})


class ResultValidationTests(unittest.TestCase):
    def setUp(self):
        token = issue_context(uid="user", household_id=7, mode="normal", key="key", ttl_seconds=220)
        self.context = verify_context(token, key="key")
        registry.open(self.context)
        self.addCleanup(registry.close, self.context)

    def test_tool_not_executed_and_failed_search_cannot_be_not_found(self):
        with self.assertRaises(MastraResponseError):
            validate_result(output(), self.context, set())
        registry.record(self.context, None)
        registry.record(self.context, search_result())
        with self.assertRaises(MastraResponseError):
            validate_result(output(), self.context, set())

    def test_whole_document_fences_preserve_original_texts(self):
        registry.record(self.context, search_result())
        for source_fence in ("json", ""):
            for stage2_fenced in (False, True):
                value = output()
                value["stage1"]["text"] = "  ```" + source_fence + "\n" + value["stage1"]["text"] + "\n```  "
                if stage2_fenced:
                    value["stage2"]["text"] = "```json\n" + value["stage2"]["text"] + "\n```"
                original = deepcopy(value)
                with self.subTest(source=source_fence, second=stage2_fenced):
                    self.assertEqual(validate_result(value, self.context, set()), original)
                    self.assertEqual(value, original)

    def test_prose_partial_fences_and_multiple_documents_are_not_extracted(self):
        registry.record(self.context, search_result())
        text = output()["stage1"]["text"]
        for source in ("提案です\n```json\n" + text + "\n```", "```json\n" + text,
                       text + text, "```json\n" + text + "\n```\n説明"):
            value = output()
            value["stage1"]["text"] = source
            with self.subTest(source=source), self.assertRaises(MastraResponseError):
                validate_result(value, self.context, set())

    def test_stage_content_ids_and_finish_reason_not_trusted(self):
        registry.record(self.context, search_result())
        changes = []
        changed = output()
        changed["stage2"]["text"] = '{"selections":[],"invented":1}'
        changes.append(changed)
        changed = output()
        changed["stage1"]["finishReason"] = "length"
        changes.append(changed)
        changes.append(output([{"recipe_id": "900", "reason": "unknown", "alternatives": []}]))
        changed = output()
        changed["readyForDomainValidation"] = False
        changes.append(changed)
        for changed in changes:
            with self.subTest(changed=changed), self.assertRaises(MastraResponseError):
                validate_result(changed, self.context, set())

    def test_id_only_alternatives_require_direct_relation_and_reject_recipient_fields(self):
        import tests.test_recipe_search as fixtures
        # Use DB-search output schemas, not a public proposal payload.
        first = fixtures.RecipeSearchContractTests().recipe()
        second = first.model_copy(update={"id": "202"})
        registry.record(self.context, RecipeSearchResult(candidate_ids=[first.id], recipes=[first, second],
            alternative_relations=[RecipeSearchAlternative(recipe_id=first.id, alternative_recipe_id="202",
                                                           dislike_tag_code=None)]))
        item = {"recipe_id": first.id, "reason": "reason", "alternatives": [{"recipe_id": "202"}]}
        self.assertEqual(validate_result(output([item]), self.context, {"m1"})["formatted"], {"selections": [item]})
        for key, value in (("member_refs", ["m1"]), ("member_refs", ["m2"]), ("recipe_id", first.id)):
            bad = deepcopy(item)
            bad["alternatives"][0][key] = value
            with self.assertRaises(MastraResponseError):
                validate_result(output([bad]), self.context, {"m1"})

    def test_acquired_alternative_is_not_a_main_candidate_even_if_mastra_claims_ready(self):
        from tests.test_recipe_search import RecipeSearchContractTests
        main = RecipeSearchContractTests().recipe()
        alternative = main.model_copy(update={"id": "202", "can_be_main_meal": True})
        registry.record(self.context, RecipeSearchResult(candidate_ids=[main.id], recipes=[main, alternative],
            alternative_relations=[RecipeSearchAlternative(recipe_id=main.id, alternative_recipe_id="202",
                                                           dislike_tag_code="curry")]))
        value = output([{"recipe_id": "202", "reason": "代替を主料理として誤選択", "alternatives": []}])
        original = deepcopy(value)
        with self.assertRaises(MastraResponseError):
            validate_result(value, self.context, {"m1"})
        self.assertEqual(value, original)

    def test_repeated_alternative_ids_are_preserved_and_stage2_cannot_merge_them(self):
        from tests.test_recipe_search import RecipeSearchContractTests
        first = RecipeSearchContractTests().recipe()
        second = first.model_copy(update={"id": "202"})
        registry.record(self.context, RecipeSearchResult(candidate_ids=[first.id], recipes=[first, second],
            alternative_relations=[RecipeSearchAlternative(recipe_id=first.id, alternative_recipe_id="202",
                                                           dislike_tag_code="curry")]))
        item = {"recipe_id": first.id, "reason": "reason", "alternatives": [{"recipe_id": "202"}] * 2}
        raw = output([item])
        original = deepcopy(raw)
        self.assertEqual(validate_result(raw, self.context, {"m1"}), original)
        self.assertEqual(raw, original)
        changed = output([dict(item, alternatives=[{"recipe_id": "202"}])])
        raw["stage2"] = changed["stage2"]
        raw["formatted"] = changed["formatted"]
        with self.assertRaises(MastraResponseError):
            validate_result(raw, self.context, {"m1"})

    def test_three_day_slots_are_explicit_and_unique_not_inferred_from_array_order(self):
        from tests.test_recipe_search import RecipeSearchContractTests
        recipe = RecipeSearchContractTests().recipe()
        registry.record(self.context, RecipeSearchResult(candidate_ids=[recipe.id], recipes=[recipe],
                                                         alternative_relations=[]))
        selected = {'recipe_id': recipe.id, 'reason': '登録候補', 'alternatives': [], 'day': 3, 'meal': 'dinner'}
        original = output([selected])
        self.assertEqual(validate_result(original, self.context, set(), kind='three_days'), original)
        for bad in ([{k: v for k, v in selected.items() if k != 'day'}], [selected, selected],
                    [{**selected, 'day': True}], [{**selected, 'day': 4}], [{**selected, 'meal': '朝'}]):
            with self.subTest(selections=bad), self.assertRaises(MastraResponseError):
                validate_result(output(bad), self.context, set(), kind='three_days')
        with self.assertRaises(MastraResponseError):
            validate_result(original, self.context, set(), kind='today')

    def test_acquired_recipe_data_is_detached_and_changes_between_tools_fail_closed(self):
        from tests.test_recipe_search import RecipeSearchContractTests
        recipe = RecipeSearchContractTests().recipe()
        value = RecipeSearchResult(candidate_ids=[recipe.id], recipes=[recipe], alternative_relations=[])
        registry.record(self.context, value)
        expected = registry.snapshot(self.context)['recipe_data']
        snapshot = registry.snapshot(self.context)
        snapshot['recipe_data'][recipe.id]['ingredients'].append({'test': 'mutated snapshot'})
        self.assertEqual(registry.snapshot(self.context)['recipe_data'], expected)
        recipe.name = 'changed while generating'
        with self.assertRaises(ValueError):
            registry.record(self.context, value)
        with self.assertRaises(MastraResponseError):
            validate_result(output(), self.context, set())


class InternalSearchHttpTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {**ENV, "DATABASE_URL": "postgresql://unused@localhost/unused",
                                               "REDIS_URL": "redis://localhost/0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.app = importlib.import_module("main").app
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        from routers import internal_recipes
        self.route = internal_recipes
        token = issue_context(uid="user", household_id=7, mode="normal", key=ENV["MEAL_CONTEXT_SIGNING_KEY"], ttl_seconds=220)
        self.token = token
        self.context = verify_context(token, key=ENV["MEAL_CONTEXT_SIGNING_KEY"])
        registry.open(self.context)
        self.addCleanup(registry.close, self.context)

    def test_signed_context_success_and_rejected_public_auth(self):
        with mock.patch.object(self.route, "run_search", return_value=search_result().model_dump(mode="json")) as run:
            for token in ("", "test-service-token", "firebase-token", self.token + "x"):
                response = self.client.post("/internal/v1/recipes/search", headers={"Authorization": "Bearer " + token}, json={})
                self.assertEqual(response.status_code, 401)
            run.assert_not_called()
            response = self.client.post("/internal/v1/recipes/search", headers={"Authorization": "Bearer " + self.token}, json={})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), search_result().model_dump(mode="json"))

    def test_client_household_or_search_codes_cannot_override_signed_scope(self):
        with mock.patch.object(self.route, "run_search") as run:
            for body in ({"household_id": "8"}, {"stock_subcategory_codes": ["foreign"]}, {"mode": "no_fire"}):
                r = self.client.post("/internal/v1/recipes/search", headers={"Authorization": "Bearer " + self.token}, json=body)
                self.assertEqual(r.status_code, 422)
            run.assert_not_called()

    def test_disabled_database_errors_and_expired_tokens_are_distinct(self):
        with mock.patch.dict(os.environ, {"MEAL_AGENT_ENABLED": "0"}):
            self.assertEqual(self.client.post("/internal/v1/recipes/search", json={}).status_code, 503)
        old = issue_context(uid="user", household_id=7, mode="normal", key=ENV["MEAL_CONTEXT_SIGNING_KEY"], ttl_seconds=1, now=1)
        self.assertEqual(self.client.post("/internal/v1/recipes/search", headers={"Authorization": "Bearer " + old}, json={}).status_code, 401)
        with mock.patch.object(self.route, "run_search", side_effect=RuntimeError("private SQL credential")):
            r = self.client.post("/internal/v1/recipes/search", headers={"Authorization": "Bearer " + self.token}, json={})
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("private", r.text)

    def test_internal_route_not_added_to_public_openapi(self):
        self.assertNotIn("/internal/v1/recipes/search", self.client.get("/openapi.json").json()["paths"])

    def test_closed_generation_rejects_even_unexpired_signature_before_db(self):
        registry.close(self.context)
        with mock.patch.object(self.route, "run_search") as run:
            r = self.client.post("/internal/v1/recipes/search", headers={"Authorization": "Bearer " + self.token}, json={})
        self.assertEqual(r.status_code, 401)
        run.assert_not_called()

    def test_expired_monotonic_scope_is_rejected_before_search_dispatch(self):
        now = [0]
        registry.open(self.context, MealDeadline(1, clock=lambda: now[0]))
        now[0] = 1
        with mock.patch.object(self.route, "run_search") as run:
            response = self.client.post("/internal/v1/recipes/search",
                                        headers={"Authorization": "Bearer " + self.token}, json={})
        self.assertEqual(response.status_code, 504)
        run.assert_not_called()

    def test_health_remains_available_when_mastra_disabled_or_unavailable(self):
        main = importlib.import_module("main")
        for enabled in ("0", "1"):
            with mock.patch.dict(os.environ, {"MEAL_AGENT_ENABLED": enabled,
                                             "MASTRA_GENERATE_URL": "http://127.0.0.1:1/unavailable"}), \
                    mock.patch.object(main.psycopg, "connect"), mock.patch.object(main.redis.Redis, "from_url"):
                r = self.client.get("/health")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json()["status"], "ok")

    def test_disconnect_cancels_search_worker_budget(self):
        started, release, finished, stopped = (threading.Event() for _ in range(4))

        def run(_context, deadline):
            started.set()
            release.wait(1)
            try:
                deadline.check()
            except MealWorkCancelled:
                stopped.set()
            finally:
                finished.set()
            return search_result().model_dump(mode="json")

        async def disconnected():
            await asyncio.to_thread(started.wait, 1)
            return True

        async def exercise():
            with mock.patch.object(self.route, "run_search", run):
                try:
                    with self.assertRaises(ApiException) as caught:
                        await self.route.search_recipes(self.route.EmptySearchRequest(),
                                                       SimpleNamespace(is_disconnected=disconnected), self.context)
                    self.assertEqual(caught.exception.status_code, 499)
                finally:
                    release.set()
                    self.assertTrue(await asyncio.to_thread(finished.wait, 1))

        asyncio.run(exercise())
        self.assertTrue(stopped.is_set())
        registry.deadline(self.context).check()  # only this search, not another call, was cancelled

    def test_search_uses_parent_deadline_and_signals_worker_on_timeout(self):
        registry.open(self.context, MealDeadline(0.03))
        release, finished, stopped = (threading.Event() for _ in range(3))

        def run(_context, deadline):
            release.wait(1)
            try:
                deadline.check()
            except (TimeoutError, MealWorkCancelled):
                stopped.set()
            finally:
                finished.set()
            return search_result().model_dump(mode="json")

        async def disconnected():
            return False

        async def exercise():
            with mock.patch.object(self.route, "run_search", run):
                try:
                    with self.assertRaises(ApiException) as caught:
                        await self.route.search_recipes(self.route.EmptySearchRequest(),
                                                       SimpleNamespace(is_disconnected=disconnected), self.context)
                    self.assertEqual(caught.exception.status_code, 504)
                finally:
                    release.set()
                    self.assertTrue(await asyncio.to_thread(finished.wait, 1))

        asyncio.run(exercise())
        self.assertTrue(stopped.is_set())
