"""「作った」で在庫を減らす API の入力と返事の形(#135・API設計 §7-6)。

- ID は数字の文字列(API設計 1-3)。数値で送られたら 422
- 同じ在庫を2回書く・大袋の残量だけあって version がない、などの矛盾は 422
- 返事は、はじめての成功も同じキーの送り直しも同じ形
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from schemas.recipe_search import RecipeId

RemainingLevel = Literal["full", "half", "low", "empty"]
# 1回の「作った」ごとのキー(DB は varchar(100))。見える ASCII 文字だけ(空白・日本語は入れない)
IdempotencyKey = Annotated[str, StringConstraints(pattern=r"^[\x21-\x7e]{1,100}$")]
# 1食で使う在庫の数は多くないので、上限を決めておく(大きすぎる本文を受けとらない)
MAX_STOCKS = 50


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ExpectedStockVersion(_Request):
    stock_id: RecipeId
    version: Annotated[int, Field(ge=1)]


class BulkRemainingUpdate(_Request):
    stock_id: RecipeId
    remaining_level: RemainingLevel


class CookCompleteRequest(_Request):
    suggestion_id: RecipeId
    idempotency_key: IdempotencyKey
    # 減らす在庫・残量を直す大袋の、ぜんぶの version(API設計 §7-6「更新対象の完全性」)
    expected_stock_versions: Annotated[list[ExpectedStockVersion], Field(max_length=MAX_STOCKS)]
    bulk_remaining_updates: Annotated[list[BulkRemainingUpdate], Field(max_length=MAX_STOCKS)] = []

    @model_validator(mode="after")
    def no_contradictions(self):
        expected = [v.stock_id for v in self.expected_stock_versions]
        bulk = [b.stock_id for b in self.bulk_remaining_updates]
        if len(set(expected)) != len(expected):
            raise ValueError("expected_stock_versions に同じ在庫が2回あります")
        if len(set(bulk)) != len(bulk):
            raise ValueError("bulk_remaining_updates に同じ在庫が2回あります")
        if not set(bulk) <= set(expected):
            raise ValueError("残量を直す大袋の version がありません")
        return self


class _Response(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UpdatedCountStock(_Response):
    """数で管理する在庫を減らしたあと"""

    stock_id: str
    version: int
    quantity: int
    unit_code: str | None


class UpdatedBulkStock(_Response):
    """大袋の残量を直したあと"""

    stock_id: str
    version: int
    remaining_level: RemainingLevel


class CookShortage(_Response):
    """足りなかった物・量がわからなかった物。わからない数は null(0 にしない)"""

    stock_id: str
    requested_quantity: int | None
    actually_deducted_quantity: int | None
    shortage_quantity: int | None
    unit_code: str | None
    reason_code: Literal["INSUFFICIENT_STOCK", "CALCULATION_UNKNOWN"]


class CookCompleteResponse(_Response):
    completion_id: str
    status: Literal["completed"]
    suggestion_id: str
    updated_stocks: list[UpdatedCountStock | UpdatedBulkStock]
    shortages: list[CookShortage]
