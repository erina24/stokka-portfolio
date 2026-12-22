"""Authenticated household shopping API; GET reads only, POST checks common entitlement."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BeforeValidator

from core.auth import CurrentUser, get_current_user
from schemas.shopping_lists import ShoppingListRequest, ShoppingListResponse
from services.shopping_list_storage import ShoppingListService

router = APIRouter(prefix="/v1/shopping-lists", tags=["shopping-lists"])


def get_shopping_list_service() -> ShoppingListService:
    return ShoppingListService()


def query_days(value):
    if value not in ("3", "7"):
        raise ValueError("days must be 3 or 7")
    return int(value)


@router.get("", response_model=ShoppingListResponse)
def get_shopping_list(user: CurrentUser = Depends(get_current_user), days: Annotated[int, Query(), BeforeValidator(query_days)] = 3,
                      service: ShoppingListService = Depends(get_shopping_list_service)) -> ShoppingListResponse:
    return service.get_response(user, days)


@router.post("", response_model=ShoppingListResponse)
def post_shopping_list(request: ShoppingListRequest, user: CurrentUser = Depends(get_current_user),
                       service: ShoppingListService = Depends(get_shopping_list_service)) -> ShoppingListResponse:
    return service.recalculate(user, request.days)
