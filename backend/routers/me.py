"""アカウントの初期化 API(API設計 1-2)

- POST /v1/me/bootstrap : 家庭とユーザーがなければ作る(201)、あれば今の情報を返す(200)。2回呼んでも家庭は増えない
- GET  /v1/me           : 今の情報を返す(200)。まだ作っていなければ 404 ACCOUNT_NOT_INITIALIZED
- ID は文字列で返す(API設計 1-3・11/19 合意:DB は数字、API は文字列)
"""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from core.errors import ApiException
from database import get_db
from services.account_repository import Account, AccountRepository, SqlAccountRepository

router = APIRouter(prefix="/v1/me", tags=["me"])


def get_account_repository(db: Session = Depends(get_db)) -> AccountRepository:
    """本物の DB を使う。テストではこれを InMemoryAccountRepository に差しかえる"""
    return SqlAccountRepository(db)


class MeResponse(BaseModel):
    user_id: str
    household_id: str
    family_setup_complete: bool


def _to_response(a: Account) -> MeResponse:
    return MeResponse(user_id=str(a.user_id), household_id=str(a.household_id), family_setup_complete=a.family_setup_complete)


@router.post("/bootstrap", response_model=MeResponse)
def bootstrap(
    response: Response,
    user: CurrentUser = Depends(get_current_user),
    repo: AccountRepository = Depends(get_account_repository),
) -> MeResponse:
    account, created = repo.create_if_absent(user.uid, user.email)
    response.status_code = 201 if created else 200
    return _to_response(account)


@router.get("", response_model=MeResponse)
def get_me(
    user: CurrentUser = Depends(get_current_user),
    repo: AccountRepository = Depends(get_account_repository),
) -> MeResponse:
    account = repo.find_by_uid(user.uid)
    if account is None:
        raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
    return _to_response(account)
