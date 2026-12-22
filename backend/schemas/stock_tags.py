"""用途タグの一覧(#134・API設計 §3-6)。名前は # なしで返す。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class StockTagResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, Field(pattern=r"^[0-9]+$")]
    name: Annotated[str, Field(min_length=1, max_length=20)]
    # このタグが付いている在庫の数(0 のタグも候補として返す)
    stock_count: Annotated[int, Field(ge=0)]


class StockTagListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[StockTagResponse]
