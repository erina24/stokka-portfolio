"""Shared template defaults from API design v0.3.5 §4-2.

Nullable keys remain present. The recommendation flag comes from the DB
master added by PR #95, not a fixed list of recommended products.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StockTemplateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: Annotated[str, Field(pattern=r"^[0-9]+$")]
    name: str
    category_major_code: str
    category_minor_code: str | None
    stockpile_group_code: str | None
    stockpile_group_name: str | None
    quantity_type: Literal["count", "bulk"]
    is_recommended: Annotated[bool, Field(strict=True)]
    unit_code: str | None
    content_amount: Annotated[
        float, Field(strict=True, allow_inf_nan=False, gt=0, le=999999.99)
    ] | None
    content_unit: Literal["g", "ml"] | None

    @model_validator(mode="after")
    def validate_content_pair(self) -> "StockTemplateResponse":
        if (self.content_amount is None) != (self.content_unit is None):
            raise ValueError("content_amount and content_unit must be provided together")
        return self


class StockTemplateListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[StockTemplateResponse]
