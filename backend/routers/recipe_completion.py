"""「作った」で在庫を減らす API(POST /v1/recipes/{id}/complete・#135・API設計 §7-6)

- ログインが必要。家庭はトークンの人から決める(画面から送られた家庭 ID は使わない)
- まだ家庭を作っていない人は 404 ACCOUNT_NOT_INITIALIZED(在庫 API と同じ)
- レシピ詳細(GET /v1/recipes/{id})は別の担当なので、このファイルには「作った」だけを置く
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from core.errors import ApiException
from database import get_db
from schemas.cook_completion import CookCompleteRequest, CookCompleteResponse
from services.account_repository import SqlAccountRepository
from services.cook_completion_service import CookCompletionService, recipe_database_id

router = APIRouter(prefix="/v1/recipes", tags=["recipes"])


def get_current_household_id(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> int:
    account = SqlAccountRepository(db).find_by_uid(user.uid)
    if account is None:
        raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
    return account.household_id


def get_cook_completion_service(db: Session = Depends(get_db)) -> CookCompletionService:
    return CookCompletionService(db)


@router.post("/{recipe_id}/complete", response_model=CookCompleteResponse)
def complete_recipe(
    recipe_id: Annotated[str, Path(pattern=r"^[0-9]+$")],
    request: CookCompleteRequest,
    household_id: int = Depends(get_current_household_id),
    service: CookCompletionService = Depends(get_cook_completion_service),
) -> CookCompleteResponse:
    database_id = recipe_database_id(recipe_id)
    if database_id is None:
        raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")
    return service.complete(household_id, database_id, request)
