"""Nullable scan candidates, separate from stock creation input."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictStr, conint


ReviewField = Literal[
    "name",
    "category_major_code",
    "category_major_custom",
    "category_minor_code",
    "quantity_type",
    "quantity",
    "unit_code",
    "expires_on",
    "expiry_precision",
    "expiry_type",
]


class StockScanCandidate(BaseModel):
    name: StrictStr | None = None
    category_major_code: StrictStr | None = None
    category_major_custom: StrictStr | None = None
    category_minor_code: StrictStr | None = None
    quantity_type: Literal["count", "bulk"] | None = None
    quantity: conint(strict=True, ge=0, le=999) | None = None
    unit_code: StrictStr | None = None
    expires_on: StrictStr | None = None
    expiry_precision: Literal["day", "month"] | None = None
    expiry_type: Literal["best_before", "use_by"] | None = None

    model_config = ConfigDict(extra="forbid")


class StockScanResponse(BaseModel):
    status: Literal["needs_review", "unreadable"]
    candidate: StockScanCandidate | None
    review_fields: list[ReviewField]
    message: StrictStr
