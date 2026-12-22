"""Authenticated stock CRUD API (Issue #19, API design v0.3.3 §3)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from core.errors import ApiException
from database import get_db
from schemas.stock import StockCreateRequest, StockListResponse, StockPatchRequest, StockResponse
from services.account_repository import SqlAccountRepository
from services.stock_service import StockService


router = APIRouter(prefix="/v1/stocks", tags=["stocks"])


def get_current_household_id(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> int:
    # Stock requests never create a household or trust a client household ID.
    account = SqlAccountRepository(db).find_by_uid(user.uid)
    if account is None:
        raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
    return account.household_id


def get_stock_service(db: Session = Depends(get_db)) -> StockService:
    return StockService(db)


@router.post("", status_code=201, response_model=StockResponse)
def create_stock(
    request: StockCreateRequest,
    household_id: int = Depends(get_current_household_id),
    service: StockService = Depends(get_stock_service),
) -> StockResponse:
    return service.create(household_id, request)


@router.get("", response_model=StockListResponse)
def list_stocks(
    household_id: int = Depends(get_current_household_id),
    service: StockService = Depends(get_stock_service),
) -> StockListResponse:
    return StockListResponse(items=service.list_stocks(household_id))


@router.get("/{stock_id}", response_model=StockResponse)
def get_stock(
    stock_id: Annotated[str, Path(pattern=r"^[0-9]+$")],
    household_id: int = Depends(get_current_household_id),
    service: StockService = Depends(get_stock_service),
) -> StockResponse:
    stock = service.get_stock(household_id, stock_id)
    if stock is None:
        raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")
    return stock


@router.patch("/{stock_id}", response_model=StockResponse)
def patch_stock(
    stock_id: Annotated[str, Path(pattern=r"^[0-9]+$")],
    request: StockPatchRequest,
    household_id: int = Depends(get_current_household_id),
    service: StockService = Depends(get_stock_service),
) -> StockResponse:
    return service.patch(household_id, stock_id, request)


@router.delete("/{stock_id}", status_code=204, response_class=Response)
def delete_stock(
    stock_id: Annotated[str, Path(pattern=r"^[0-9]+$")],
    household_id: int = Depends(get_current_household_id),
    service: StockService = Depends(get_stock_service),
) -> Response:
    service.delete(household_id, stock_id)
    return Response(status_code=204)
