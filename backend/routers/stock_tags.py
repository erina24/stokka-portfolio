"""用途タグの一覧 API(#134・API設計 §3-6)。

見るのは無料でもできる(有料の判定は、タグを付ける・外すときだけ。stock_service.py)。
家庭は認証したユーザーから決める(在庫 API と同じ。画面から家庭IDは受けとらない)。
"""

from fastapi import APIRouter, Depends

from routers.stocks import get_current_household_id, get_stock_service
from schemas.stock_tags import StockTagListResponse
from services.stock_service import StockService


router = APIRouter(prefix="/v1/stock-tags", tags=["stocks"])


@router.get("", response_model=StockTagListResponse)
def list_stock_tags(
    household_id: int = Depends(get_current_household_id),
    service: StockService = Depends(get_stock_service),
) -> StockTagListResponse:
    return StockTagListResponse(items=service.list_tags(household_id))
