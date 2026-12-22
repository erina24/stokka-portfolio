"""Today's public connection contract (API v0.3.7 §7-3)."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator, WithJsonSchema

from schemas.recipe_search import RecipeId


JsonNumber = Annotated[Decimal, WithJsonSchema({'type': 'number'}, mode='serialization')]


class MealSuggestionsRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    max_results: Annotated[int, Field(ge=1, le=3)] = 3


class _Response(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True, allow_inf_nan=False)

    @field_serializer('*', when_used='json', check_fields=False)
    def numeric_json(self, value):
        # Keep Decimal through calculation; only public JSON uses numeric values.
        if isinstance(value, Decimal):
            return int(value) if value == value.to_integral_value() else float(value)
        return value


class AgeGroupCounts(_Response):
    adult: Annotated[int, Field(ge=0)]
    elementary: Annotated[int, Field(ge=0)]
    preschool: Annotated[int, Field(ge=0)]


class SuggestedStockUse(_Response):
    stock_id: RecipeId
    stock_version: Annotated[int, Field(ge=1)]
    stock_name: str
    expires_on: date | None
    expiry_precision: Literal['day', 'month'] | None
    quantity: Annotated[int, Field(gt=0)] | None
    unit_code: str | None
    calculation_status: Literal['verified', 'unknown']

    @model_validator(mode='after')
    def unknown_quantity(self):
        if (self.quantity is None) != (self.calculation_status == 'unknown'):
            raise ValueError('Unknown use must retain null quantity')
        return self


class AdditionalIngredient(_Response):
    name: str
    quantity_text: str | None


class SuggestedAlternative(_Response):
    member_ids: Annotated[list[RecipeId], Field(min_length=1)]
    display_reason: str
    recipe_id: RecipeId
    recipe_name: str
    servings: Annotated[JsonNumber, Field(gt=0, le=Decimal('999.9'))]
    age_group_counts: AgeGroupCounts


class SuggestedMeal(_Response):
    suggestion_id: RecipeId
    recipe_id: RecipeId
    recipe_name: str
    servings: Annotated[JsonNumber, Field(gt=0, le=Decimal('999.9'))]
    age_group_counts: AgeGroupCounts
    cooking_minutes: Annotated[int, Field(ge=0)]
    reason: str
    nutrition_groups: list[Literal['staple', 'protein', 'vegetable']]
    no_fire: bool
    no_cooking_water: bool
    stock_uses: list[SuggestedStockUse]
    additional_ingredients: list[AdditionalIngredient]
    alternatives: list[SuggestedAlternative]


class MealWater(_Response):
    reference_period_days: Literal[3]
    reference_required_ml: Annotated[JsonNumber, Field(ge=0)]
    stock_available_ml: Annotated[JsonNumber, Field(ge=0)] | None
    stock_known_ml: Annotated[JsonNumber, Field(ge=0)]
    shortage_ml: Annotated[JsonNumber, Field(ge=0)] | None
    calculation_status: Literal['verified', 'partial', 'unknown']
    message: str


class TodayMealResponse(_Response):
    status: Literal['success', 'not_found']
    suggestions: Annotated[list[SuggestedMeal], Field(max_length=3)]
    member_count: Annotated[int, Field(ge=0)]
    water: MealWater
    message: str

    @model_validator(mode='after')
    def status_and_candidates(self):
        if (self.status == 'not_found') != (not self.suggestions):
            raise ValueError('Candidate count must match status')
        return self
