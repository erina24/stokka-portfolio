"""家族の条件の API(GET・PUT /v1/family・#32・API設計 §5-1)

- ログインが必要。家庭はトークンの人から決める(画面から送られた家庭 ID は使わない)
- まだ家庭を作っていない人は 404 ACCOUNT_NOT_INITIALIZED(GET /v1/me と同じ)
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from core.errors import ApiException
from database import get_db
from schemas.family import FamilyPutRequest, FamilyResponse
from services.account_repository import SqlAccountRepository
from services.family_service import FamilyService

router = APIRouter(prefix="/v1/family", tags=["family"])


def get_current_household_id(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> int:
    account = SqlAccountRepository(db).find_by_uid(user.uid)
    if account is None:
        raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
    return account.household_id


def get_family_service(db: Session = Depends(get_db)) -> FamilyService:
    return FamilyService(db)


@router.get("", response_model=FamilyResponse)
def get_family(
    household_id: int = Depends(get_current_household_id),
    service: FamilyService = Depends(get_family_service),
) -> FamilyResponse:
    return service.get_family(household_id)


@router.put("", response_model=FamilyResponse)
def put_family(
    request: FamilyPutRequest,
    household_id: int = Depends(get_current_household_id),
    service: FamilyService = Depends(get_family_service),
) -> FamilyResponse:
    return service.put_family(household_id, request)
