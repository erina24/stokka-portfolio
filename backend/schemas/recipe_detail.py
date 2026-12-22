"""Public recipe detail. Registered master quantities are not proposal snapshots.

#146-compatible display keys plus structured master fields from API §7-5.
Decimal stays exact internally; JSON uses numbers (no intermediate rounding).
Missing persisted context is explicit null, never a fabricated empty result.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, WithJsonSchema

from schemas.meal_proposals import Kind, Mode, SnapshotShortage
from schemas.meal_suggestions import AdditionalIngredient, AgeGroupCounts
from schemas.recipe_search import RecipeId, RecipeSearchTag

Number = Annotated[
    Decimal,
    PlainSerializer(float, return_type=float, when_used="json"),
    WithJsonSchema({"type": "number"}, mode="serialization"),
]


class _Response(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, revalidate_instances="always")


class RecipeDetailIngredient(_Response):
    ingredient_id: RecipeId
    name: str
    quantity_text: str | None
    amount: Annotated[Number, Field(gt=0)] | None
    unit_code: str | None
    from_stock: bool
    category_major_code: str | None
    category_minor_code: str | None


class RecipeDetailStockUse(_Response):
    stock_id: RecipeId | None
    stock_version: Annotated[int, Field(ge=1)] | None
    stock_name: str
    expires_on: date | None
    expiry_precision: Literal["day", "month"] | None
    quantity: Annotated[int, Field(gt=0)] | None
    unit_code: str | None
    calculation_status: Literal["verified", "unknown"]


class RecipeDetailAlternative(_Response):
    recipe_id: RecipeId
    name: str
    servings: Annotated[int, Field(gt=0)]
    cooking_minutes: Annotated[int, Field(ge=0)]
    dislike_tag_code: str | None


class RecipeDetailSuggestedAlternative(_Response):
    age_group_counts: AgeGroupCounts | None
    recipe_id: RecipeId
    servings: Annotated[Number, Field(gt=0)]
    member_ids: list[RecipeId]
    display_reason: str


class RecipeDetailShortage(SnapshotShortage):
    # Same persisted per-meal meaning; public JSON uses a number, not a Decimal string.
    missing_quantity: Annotated[Number, Field(ge=0)] | None


class RecipeSuggestionContext(_Response):
    age_group_counts: AgeGroupCounts | None
    suggestion_id: RecipeId
    recipe_id: RecipeId
    kind: Kind
    mode: Mode
    servings: Annotated[Number, Field(gt=0)]
    stock_uses: list[RecipeDetailStockUse]
    alternatives: list[RecipeDetailSuggestedAlternative]
    # Persisted per-meal display snapshot; legacy missing snapshots remain null.
    # Additional ingredients match the generation API, not registered master ingredients.
    member_ids: list[RecipeId] | None
    additional_ingredients: list[AdditionalIngredient] | None
    shortages: list[RecipeDetailShortage] | None
    cooking_water_ml: Annotated[Number, Field(ge=0)] | None
    snapshot_notice: str


class RecipeDetailResponse(_Response):
    recipe_id: RecipeId
    name: str
    cooking_minutes: Annotated[int, Field(ge=0)]
    servings: Annotated[int, Field(gt=0)]
    cooking_method: str | None
    cooking_water_ml: Annotated[int, Field(ge=0)] | None
    ingredients: list[RecipeDetailIngredient]
    steps: list[str]
    note: str | None
    can_be_main_meal: bool
    uses_fire: bool
    uses_microwave: bool
    uses_cooking_water: bool
    tags: list[RecipeSearchTag]
    alternatives: list[RecipeDetailAlternative]
    suggestion: RecipeSuggestionContext | None
