"""写真読み取りAPIで、認証済み利用者の家庭をサーバー側で解決する。"""

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from core.auth import CurrentUser, get_current_user
from core.errors import INTERNAL_SERVER_ERROR_MESSAGE, ApiException
from database import SessionLocal
from models.user import User


def require_scan_household(
    user: CurrentUser = Depends(get_current_user),
) -> int:
    """検証済みFirebase UIDだけを使い、登録済み家庭IDを取得する。"""
    try:
        with SessionLocal() as db:
            household_id = db.scalar(
                select(User.household_id).where(User.firebase_uid == user.uid)
            )
    except SQLAlchemyError:
        # DBの内部情報は返さず、共通の文言を使う。
        raise ApiException(
            500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE
        ) from None

    if household_id is None:
        # API設計の GET /v1/me と同じ未初期化アカウントの意味を使う。
        raise ApiException(
            404,
            "ACCOUNT_NOT_INITIALIZED",
            "アカウントの初期設定が完了していません",
        )

    return household_id