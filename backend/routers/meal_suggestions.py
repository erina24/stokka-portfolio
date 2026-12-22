"""Authenticated today's meal entry with shared recipe reservation control."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from core.auth import CurrentUser, get_current_user
from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from schemas.meal_suggestions import MealSuggestionsRequest, TodayMealResponse
from schemas.saved_meals import SavedTodayQuery, SavedTodayResponse
from services.meal_proposal_public import MealProposalPublicReadService
from services.meal_suggestions_service import MealSuggestionsService

router = APIRouter(prefix='/v1/meal-suggestions', tags=['meal-suggestions'])


def get_meal_suggestions_service() -> MealSuggestionsService:
    # Uses the real shared quota provider; no production no-op fallback.
    return MealSuggestionsService()


def get_saved_meal_service() -> MealProposalPublicReadService:
    return MealProposalPublicReadService()


def respond_to_saved_read(operation):
    try:
        result = operation()
        return JSONResponse(result.model_dump(mode='json'), headers={'Cache-Control':'no-store'})
    except ApiException:
        raise
    except Exception:
        raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None


@router.get('', response_model=SavedTodayResponse, responses={
    401:{'description':'UNAUTHORIZED'}, 404:{'description':'ACCOUNT_NOT_INITIALIZED'},
    409:{'description':'SUGGESTION_EXPIRED'}, 422:{'description':'VALIDATION_ERROR'},
    500:{'description':'INTERNAL_SERVER_ERROR'}, 503:{'description':'AUTH_SERVICE_UNAVAILABLE'},
})
def get_saved_meal_suggestions(
    query: Annotated[SavedTodayQuery, Query()],
    user: CurrentUser = Depends(get_current_user),
    service: MealProposalPublicReadService = Depends(get_saved_meal_service),
):
    return respond_to_saved_read(lambda: service.get_today(user))


async def _disconnected(request):
    while not await request.is_disconnected():
        await asyncio.sleep(0.05)


@router.post('', response_model=TodayMealResponse)
async def create_meal_suggestions(
    body: MealSuggestionsRequest, request: Request,
    user: CurrentUser = Depends(get_current_user),
    service: MealSuggestionsService = Depends(get_meal_suggestions_service),
):
    return await respond_to_generation(request, service.generate(user, max_results=body.max_results))


async def respond_to_generation(request, operation):
    worker = watcher = None
    try:
        worker = asyncio.create_task(operation)
        watcher = asyncio.create_task(_disconnected(request))
        done, _ = await asyncio.wait((worker, watcher), return_when=asyncio.FIRST_COMPLETED)
        if watcher in done and worker not in done:
            raise asyncio.CancelledError
        response = await worker
        return JSONResponse(response.model_dump(mode='json'))
    except ApiException:
        raise
    except Exception:
        # Handled boundary: avoid Uvicorn logging SQL/driver parameters.
        raise ApiException(500, 'INTERNAL_SERVER_ERROR', INTERNAL_SERVER_ERROR_MESSAGE) from None
    finally:
        tasks = [task for task in (worker, watcher) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
