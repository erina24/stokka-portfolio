"""Three-day generation; shared Firebase, family scope, quota and cancellation."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from core.auth import CurrentUser, get_current_user
from routers.meal_suggestions import (get_meal_suggestions_service, respond_to_generation,
                                      get_saved_meal_service, respond_to_saved_read)
from schemas.meal_plans import MealPlansRequest, ThreeDayMealResponse
from services.meal_suggestions_service import MealSuggestionsService
from schemas.saved_meals import SavedPlanQuery, SavedPlanResponse
from services.meal_proposal_public import MealProposalPublicReadService

router = APIRouter(prefix='/v1/meal-plans', tags=['meal-plans'])


@router.post('', response_model=ThreeDayMealResponse)
async def create_meal_plan(
    body: MealPlansRequest, request: Request,
    user: CurrentUser = Depends(get_current_user),
    service: MealSuggestionsService = Depends(get_meal_suggestions_service),
):
    return await respond_to_generation(request, service.generate_plan(user, mode=body.mode))


@router.get('', response_model=SavedPlanResponse, responses={
    401:{'description':'UNAUTHORIZED'}, 404:{'description':'ACCOUNT_NOT_INITIALIZED'},
    409:{'description':'SUGGESTION_EXPIRED'}, 422:{'description':'VALIDATION_ERROR'},
    500:{'description':'INTERNAL_SERVER_ERROR'}, 503:{'description':'AUTH_SERVICE_UNAVAILABLE'},
})
def get_saved_meal_plan(
    query: Annotated[SavedPlanQuery, Query()],
    user: CurrentUser = Depends(get_current_user),
    service: MealProposalPublicReadService = Depends(get_saved_meal_service),
):
    return respond_to_saved_read(lambda: service.get_plan(user, mode=query.mode))
