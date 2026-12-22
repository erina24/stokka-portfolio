"""Authenticated orchestration for internal/public proposal services.

Public callers must pass CurrentUser obtained from Firebase Depends, never a UID
from JSON. The 240s budget encloses preparation, generation, format/ID validation
and the optional internal calculation/persistence processor.
"""

import asyncio
from dataclasses import dataclass, field
import json
import math
import os
import re

from core.auth import CurrentUser
from core.errors import ApiException
from core.meal_context import ContextError, issue_context, verify_context
from core.meal_deadline import MealDeadline
from database import SessionLocal
from services.mastra_client import (
    MastraConnectionError,
    MastraHttpClient,
    MastraHttpError,
    _OUTPUT_ERROR_CODES,
    _TIMEOUT_ERROR_CODES,
    MastraRequestError,
    MastraResponseError,
    MastraTimeoutError,
    _unique_object,
)
from services.meal_agent_scope import prepare_input, registry
from services.recipe_id_validation import validate_recipe_ids


async def run_meal_worker(function, *args, deadline, cancel_on_interrupt=True, **kwargs):
    """Do not race reservation release against a still-running DB worker.

    Cancellation cannot stop a Python thread already executing SQL/commit.
    Cancel its cooperative budget and wait for its transaction/Session cleanup
    before propagating cancellation. Cleanup itself gets a separate budget.
    """
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if cancel_on_interrupt:
            deadline.cancel()
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        # Consume a worker exception without replacing the original cancellation.
        if task.done() and not task.cancelled():
            task.exception()
        raise


@dataclass(frozen=True)
class MealAgentSettings:
    url: str
    token: str = field(repr=False)
    signing_key: str = field(repr=False)
    total_seconds: int
    generation_seconds: int

    @classmethod
    def from_env(cls):
        if os.getenv("MEAL_AGENT_ENABLED") != "1":
            raise ApiException(503, "MEAL_AGENT_DISABLED", "食事提案は無効です")
        try:
            total = int(os.getenv("MEAL_TOTAL_TIMEOUT_SECONDS", "240"))
            generation = int(os.getenv("MEAL_AGENT_TIMEOUT_SECONDS", "220"))
            url = os.environ["MASTRA_GENERATE_URL"]
            token, key = os.environ["MASTRA_INTERNAL_TOKEN"], os.environ["MEAL_CONTEXT_SIGNING_KEY"]
            if (not 0 < generation <= 220 or not generation < total <= 240
                    or not token.strip() or not key.strip() or any(ord(c) < 32 or ord(c) > 126 for c in token)):
                raise ValueError
            MastraHttpClient(url, timeout_seconds=total, max_response_bytes=8388608)
            return cls(url, token, key, total, generation)
        except (ValueError, KeyError, MastraRequestError):
            raise ApiException(503, "MEAL_AGENT_NOT_READY", "食事提案の設定が不足しています") from None


def _proposal_json(text: str):
    # Same whole-document rule as mastra/src/validation.mjs jsonBody().
    # This is a parsing view only: never rewrite the original stage texts.
    if not isinstance(text, str):
        raise ValueError("Invalid proposal text")
    fence = re.fullmatch(r"```(?:json)?[ \t\r\n]*\n([\s\S]*?)\n```", text.strip(" \t\r\n"))
    return json.loads(fence[1] if fence else text, object_pairs_hook=_unique_object)


def validate_result(result: dict, context, member_refs: set[str], *, deadline: MealDeadline | None = None,
                    kind: str = 'today'):
    """Recheck upstream output against actual Backend callback data, not AI claims."""
    try:
        ledger = registry.snapshot(context)
        deadline = deadline or ledger["deadline"]
        deadline.check()
        if ledger["failed"] or not ledger["calls"]:
            raise ValueError
        first, second = result["stage1"], result["stage2"]
        if first["finishReason"] != "stop" or second["finishReason"] != "stop":
            raise ValueError
        source = _proposal_json(first["text"])
        deadline.check()
        formatted = _proposal_json(second["text"])
        deadline.check()
        if source != formatted or formatted != result["formatted"] or set(formatted) != {"selections"}:
            raise ValueError
        if type(formatted["selections"]) is not list:
            raise ValueError
        if len(formatted['selections']) > (3 if kind == 'today' else 9):
            raise ValueError
        mains, alternatives = [], []
        slots = set()
        for item in formatted["selections"]:
            fields = {'recipe_id', 'reason', 'alternatives'} | ({'day', 'meal'} if kind == 'three_days' else set())
            if (set(item) != fields or not isinstance(item["reason"], str)
                    or type(item["alternatives"]) is not list or item["recipe_id"] not in ledger["candidates"]):
                raise ValueError
            if kind == 'three_days':
                if type(item['day']) is not int or item['day'] not in (1, 2, 3) \
                        or item['meal'] not in ('breakfast', 'lunch', 'dinner'):
                    raise ValueError
                slot = (item['day'], item['meal'])
                if slot in slots:
                    raise ValueError
                slots.add(slot)
            mains.append(item["recipe_id"])
            for alternative in item["alternatives"]:
                if (set(alternative) != {"recipe_id"}
                        or (item["recipe_id"], alternative["recipe_id"]) not in ledger["relations"]):
                    raise ValueError
                alternatives.append(alternative["recipe_id"])
        validate_recipe_ids(ledger["recipes"], mains, alternatives)
        if result["readyForDomainValidation"] is not True or result["domainValidation"] != "pending":
            raise ValueError
        deadline.check()
        return result  # Original stage texts, formatted output and diagnostics stay separate.
    except (ValueError, TypeError, KeyError, ContextError):
        raise MastraResponseError("Invalid internal meal proposal") from None


class MealAgentService:
    def __init__(self, *, session_factory=SessionLocal, result_processor=None):
        self.session_factory = session_factory
        self.result_processor = result_processor

    def _prepare(self, user, kind, mode, deadline, capture=None):
        with self.session_factory() as db:
            return prepare_input(db, user.uid, kind=kind, mode=mode, deadline=deadline, capture=capture)

    async def generate(self, user: CurrentUser, *, kind: str, mode: str, parent_deadline=None):
        settings = MealAgentSettings.from_env()
        if not isinstance(user, CurrentUser) or kind not in ("today", "three_days") \
                or mode not in ("normal", "no_fire", "no_cooking_water"):
            raise ValueError("Invalid server meal request")
        context = None
        deadline = (MealDeadline(settings.total_seconds) if parent_deadline is None
                    else parent_deadline.child(settings.total_seconds))
        try:
            async with asyncio.timeout(deadline.remaining()):
                capture = {} if self.result_processor is not None else None
                args = (user, kind, mode, deadline) if capture is None else (user, kind, mode, deadline, capture)
                account, payload = await asyncio.to_thread(self._prepare, *args)
                deadline.check()
                token = issue_context(uid=user.uid, household_id=account.household_id, mode=mode,
                                      key=settings.signing_key,
                                      ttl_seconds=min(settings.generation_seconds, math.ceil(deadline.remaining())))
                context = verify_context(token, key=settings.signing_key)
                registry.open(context, deadline)
                client = MastraHttpClient(settings.url, timeout_seconds=settings.total_seconds,
                                          max_response_bytes=8388608)
                try:
                    result = await client.post_json_async(payload, deadline=deadline, headers={
                        "Authorization": "Bearer " + settings.token,
                        "X-Meal-Context": token,
                        "X-Meal-Request-Id": context.request_id,
                    })
                except MastraHttpError as error:
                    # HTTP status alone cannot distinguish a bad model output
                    # from a provider/model execution failure. Only fixed causes
                    # from a bounded 502 envelope refine the existing 503 policy.
                    if error.status_code == 504 or (error.status_code == 502
                                                    and error.error_code in _TIMEOUT_ERROR_CODES):
                        failure = MastraTimeoutError('Internal AI service timed out')
                        code = error.error_code or 'MASTRA_TIMEOUT'
                    elif error.status_code == 502 and error.error_code in _OUTPUT_ERROR_CODES:
                        failure = MastraResponseError('Internal AI service returned invalid output')
                        code = error.error_code
                    else:
                        failure = error
                        code = 'MASTRA_CONNECTION_ERROR'
                    failure.request_id = context.request_id
                    failure.stage = 'mastra_response'
                    failure.internal_code = code
                    raise failure from None
                except BaseException as error:
                    if isinstance(error, (MastraResponseError, MastraConnectionError, MastraTimeoutError)):
                        error.request_id = context.request_id
                        error.stage = 'mastra_response' if isinstance(error, MastraResponseError) else 'mastra_transport'
                        error.internal_code = (
                            'MASTRA_RESPONSE_ERROR' if isinstance(error, MastraResponseError)
                            else 'MASTRA_TIMEOUT' if isinstance(error, MastraTimeoutError)
                            else 'MASTRA_CONNECTION_ERROR'
                        )
                    raise
                deadline.check()
                try:
                    result = validate_result(result, context, {m["member_ref"] for m in payload["members"]},
                                             deadline=deadline, kind=kind)
                except MastraResponseError as error:
                    error.request_id = context.request_id
                    error.stage = 'ai_output_validation'
                    error.internal_code = 'MASTRA_RESPONSE_ERROR'
                    raise
                deadline.check()
                if self.result_processor is not None:
                    processed = await run_meal_worker(self.result_processor, user, account, payload, capture,
                                                      registry.snapshot(context), result, deadline,
                                                      deadline=deadline, request_id=context.request_id)
                    deadline.check()
                    return processed
                return result
        finally:
            deadline.cancel()
            if context is not None:
                registry.close(context)
