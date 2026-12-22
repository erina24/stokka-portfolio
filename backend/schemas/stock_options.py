"""Stock registration choices from API design v0.3.3 §4-1.

Codes and labels are DB master data, not a fixed enum or category count.
All four arrays are required; this schema does not decide HTTP/auth behavior.
"""

from pydantic import BaseModel, ConfigDict


class StockOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    label: str


class StockMinorCategoryOption(StockOption):
    major_code: str


class StockOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    major_categories: list[StockOption]
    minor_categories: list[StockMinorCategoryOption]
    units: list[StockOption]
    storage_locations: list[StockOption]
