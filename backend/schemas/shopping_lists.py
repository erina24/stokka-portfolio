"""API design v0.3.7 §7-9; pending business policy is kept out of JSON shape."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

# Public aggregate values retain JSON integer type without JS precision loss.
MAX_SAFE_INTEGER = 9007199254740991
Amount = Annotated[int, Field(strict=True, ge=0, le=MAX_SAFE_INTEGER)]
Identifier = Annotated[str, Field(strict=True, pattern=r"^[0-9]+$")]


class ShoppingListRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: Literal[3, 7]

    @field_validator("days", mode="before")
    @classmethod
    def integer_days(cls, value):
        if type(value) is not int:
            raise ValueError("days must be a JSON integer")
        return value


class ShoppingListItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    stockpile_group_code: str = Field(min_length=1)
    stockpile_group_name: str = Field(min_length=1)
    amount_unit: Literal["ml", "meal", "times"]
    required_amount: Amount
    stock_amount: Amount | None
    shortage_amount: Amount | None
    stock_unknown_reasons: list[str]

    @model_validator(mode="after")
    def quantities_and_reasons(self):
        reasons = self.stock_unknown_reasons
        if any(not reason.strip() or len(reason) > 50 for reason in reasons) or len(set(reasons)) != len(reasons):
            raise ValueError("Invalid or duplicate unknown reasons")
        if self.stock_amount is None:
            if not reasons or self.shortage_amount is not None:
                raise ValueError("Unknown stock requires reasons and an unknown shortage")
        elif reasons or self.shortage_amount != max(self.required_amount-self.stock_amount, 0):
            raise ValueError("Known stock must have a consistent shortage and no unknown reasons")
        return self


class UnclassifiedStockResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    stock_id: Identifier
    stock_name: str


class ShoppingListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["saved", "not_created"]
    shopping_list_id: Identifier | None
    days: Literal[3, 7]
    member_count: Annotated[int, Field(strict=True, ge=0)]
    total_portion: Decimal = Field(ge=0, allow_inf_nan=False)
    calculated_at: AwareDatetime | None
    can_recalculate: bool
    items: list[ShoppingListItemResponse]
    unclassified_stocks: list[UnclassifiedStockResponse]

    @field_serializer("total_portion", when_used="json", return_type=float)
    def portion_number(self, value: Decimal) -> float:
        return float(value)

    @model_validator(mode="after")
    def saved_or_not_created(self):
        if self.status == "saved":
            if self.shopping_list_id is None or not isinstance(self.calculated_at, datetime) or not self.items:
                raise ValueError("Saved result requires ID, timestamp and calculation items")
        elif self.shopping_list_id is not None or self.calculated_at is not None or self.items or self.unclassified_stocks:
            raise ValueError("Not-created result cannot contain saved fields")
        return self
