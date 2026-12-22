"""苦手な物の候補の API の出力(GET /v1/food-tags・#32 家族の条件)"""

from pydantic import BaseModel


class FoodTagOut(BaseModel):
    code: str
    name: str


class FoodTagGroupOut(BaseModel):
    # グループの目印(家族の苦手な物の group_code と同じ値・12/3 ゆりさんの提案)
    group_code: str
    name: str
    tags: list[FoodTagOut]


class FoodTagsResponse(BaseModel):
    # 食材の候補(グループごと)。画面ではグループを開いて選ぶ
    ingredient_groups: list[FoodTagGroupOut]
    # グループに入っていない食材の候補
    ungrouped_ingredients: list[FoodTagOut]
    # 味付けの候補
    flavors: list[FoodTagOut]
