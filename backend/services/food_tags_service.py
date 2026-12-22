"""苦手な物の候補を food_tags から読む(GET /v1/food-tags・#32 家族の条件)

- 読むだけ。候補を足す・直すのは seed(backend/data/ の JSON)のまま
- kind=other(デザートなど)は苦手な物の候補に出さない(DB設計 4-12d)
- 並び順は sort_order → code
- ログインが必要。家族の設定が終わっていなくても使える(はじめての家族の設定で使うため・12/3 ゆりさん)
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import FoodTag, FoodTagGroup
from schemas.food_tags import FoodTagGroupOut, FoodTagOut, FoodTagsResponse


def list_food_tags(db: Session) -> FoodTagsResponse:
    groups = list(db.scalars(select(FoodTagGroup).order_by(FoodTagGroup.sort_order, FoodTagGroup.code)))
    tags = db.scalars(
        select(FoodTag).where(FoodTag.kind.in_(("ingredient", "flavor"))).order_by(FoodTag.sort_order, FoodTag.code)
    )

    # グループの code → そのグループの候補
    by_group: dict[str, list[FoodTagOut]] = {group.code: [] for group in groups}
    ungrouped: list[FoodTagOut] = []
    flavors: list[FoodTagOut] = []
    for tag in tags:
        item = FoodTagOut(code=tag.code, name=tag.name)
        if tag.kind == "flavor":
            flavors.append(item)
        elif tag.group_code in by_group:
            by_group[tag.group_code].append(item)
        else:
            ungrouped.append(item)

    return FoodTagsResponse(
        ingredient_groups=[
            FoodTagGroupOut(group_code=group.code, name=group.name, tags=by_group[group.code]) for group in groups
        ],
        ungrouped_ingredients=ungrouped,
        flavors=flavors,
    )
