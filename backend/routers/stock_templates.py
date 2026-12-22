"""Shared stock templates: Firebase authentication, no household initialization.

API design v0.3.5 §4-2 and PR #75; recommendation flags come from DB masters.
Query and data-integrity failures use the existing safe common 500 handler.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from database import get_db
from schemas.stock_templates import StockTemplateListResponse
from services.stock_templates_service import StockTemplatesService


router = APIRouter(prefix="/v1/stock-templates", tags=["stocks"])


def get_stock_templates_service(db: Session = Depends(get_db)) -> StockTemplatesService:
    return StockTemplatesService(db)


@router.get("", response_model=StockTemplateListResponse)
def get_stock_templates(
    _user: CurrentUser = Depends(get_current_user),
    service: StockTemplatesService = Depends(get_stock_templates_service),
) -> StockTemplateListResponse:
    return service.list_templates()
