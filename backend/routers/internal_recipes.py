"""Private search callback. No Firebase/browser token or client household input."""

import asyncio
import logging
import os

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from core.meal_context import ContextError, verify_context
from core.meal_deadline import MealWorkCancelled
from database import SessionLocal
from services.meal_agent_scope import registry, scoped_search

router = APIRouter(prefix="/internal/v1/recipes", include_in_schema=False)
logger = logging.getLogger(__name__)


class EmptySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def get_search_context(authorization: str = Header(default="")):
    if os.getenv("MEAL_AGENT_ENABLED") != "1":
        raise ApiException(503, "MEAL_AGENT_DISABLED", "食事提案は無効です")
    try:
        if not authorization.startswith("Bearer "):
            raise ContextError()
        context = verify_context(authorization[7:], key=os.getenv("MEAL_CONTEXT_SIGNING_KEY", ""))
        registry.snapshot(context)
        return context
    except (ContextError, MealWorkCancelled):
        raise ApiException(401, "INTERNAL_UNAUTHORIZED", "内部認証に失敗しました") from None
    except TimeoutError:
        raise ApiException(504, "INTERNAL_SEARCH_TIMEOUT", "検索がタイムアウトしました") from None


def run_search(context, deadline):
    # This worker thread owns its own Session; do not share a request Session.
    try:
        # Include Session creation and exit: cleanup can fail after search succeeds.
        with SessionLocal() as db:
            result = scoped_search(db, context, deadline).model_dump(mode="json")
            deadline.check()
            return result
    except Exception as error:
        try:
            registry.record(context, None)
        except (ContextError, MealWorkCancelled, TimeoutError):
            pass  # Never reopen an already finished/cancelled request.
        if isinstance(error, (ContextError, TimeoutError, MealWorkCancelled, ApiException)):
            raise
        # A generic ASGI 500 handler re-raises to Uvicorn, which logs the raw
        # exception (including SQL parameters). Use the handled API boundary.
        logger.error("Internal recipe search failed")
        raise ApiException(500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE) from None


async def _disconnected(request: Request):
    while not await request.is_disconnected():
        await asyncio.sleep(0.05)


@router.post("/search")
async def search_recipes(_body: EmptySearchRequest, request: Request, context=Depends(get_search_context)):
    deadline = None
    worker = watcher = None
    try:
        deadline = registry.deadline(context).child(10)
        async with asyncio.timeout(deadline.remaining()):
            worker = asyncio.create_task(asyncio.to_thread(run_search, context, deadline))
            watcher = asyncio.create_task(_disconnected(request))
            done, _ = await asyncio.wait((worker, watcher), return_when=asyncio.FIRST_COMPLETED)
            if watcher in done:
                raise MealWorkCancelled()
            result = await worker
            deadline.check()
            response = JSONResponse(result)
            deadline.check()
            return response
    except ContextError:
        raise ApiException(401, "INTERNAL_UNAUTHORIZED", "内部認証に失敗しました") from None
    except TimeoutError:
        raise ApiException(504, "INTERNAL_SEARCH_TIMEOUT", "検索がタイムアウトしました") from None
    except MealWorkCancelled:
        raise ApiException(499, "INTERNAL_SEARCH_CANCELLED", "検索を中断しました") from None
    finally:
        if deadline is not None:
            deadline.cancel()
        tasks = [task for task in (worker, watcher) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
