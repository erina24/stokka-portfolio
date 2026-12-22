"""苦手な物の候補の API(GET /v1/food-tags・#32 家族の条件の画面で使う)

- ログインが必要(家庭の初期化はいらない。候補はどの家庭も同じ)
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from core.auth import CurrentUser, get_current_user
from database import get_db
from schemas.food_tags import FoodTagsResponse
from services.food_tags_service import list_food_tags

router = APIRouter(prefix="/v1/food-tags", tags=["family"])


@router.get("", response_model=FoodTagsResponse)
def get_food_tags(
    _user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FoodTagsResponse:
    return list_food_tags(db)
