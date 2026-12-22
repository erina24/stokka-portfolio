"""Shared stock choices (API v0.3.3 §4-1); Firebase authentication required.

Provisional policy: no household initialization requirement for shared masters.
Keep that policy separate from the household-scoped stock CRUD dependencies.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from database import get_db
from schemas.stock_options import StockOptionsResponse
from services.stock_options_service import StockOptionsService


router = APIRouter(prefix="/v1/stock-options", tags=["stocks"])


def get_stock_options_service(db: Session = Depends(get_db)) -> StockOptionsService:
    return StockOptionsService(db)


@router.get("", response_model=StockOptionsResponse)
def get_stock_options(
    _user: CurrentUser = Depends(get_current_user),
    service: StockOptionsService = Depends(get_stock_options_service),
) -> StockOptionsResponse:
    return service.get_options()
