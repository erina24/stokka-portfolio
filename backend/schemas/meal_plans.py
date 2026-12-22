"""Three-day public contract: API v0.3.7 §7-4. Saved GET uses schemas.saved_meals."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from schemas.meal_proposals import Mode, Meal, Day
from schemas.meal_suggestions import _Response, JsonNumber, MealWater, AgeGroupCounts
from schemas.recipe_search import RecipeId


class MealPlansRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Mode
    days: Annotated[int, Field(ge=3, le=3)] = 3


class PlannedAlternative(_Response):
    member_ids: Annotated[list[RecipeId], Field(min_length=1)]
    display_reason: str
    recipe_id: RecipeId
    recipe_name: str
    servings: Annotated[JsonNumber, Field(gt=0, le=999.9)]
    age_group_counts: AgeGroupCounts


class PlannedMeal(_Response):
    day: Day
    meal: Meal
    suggestion_id: RecipeId
    recipe_id: RecipeId
    recipe_name: str
    servings: Annotated[JsonNumber, Field(gt=0)]
    age_group_counts: AgeGroupCounts
    alternatives: list[PlannedAlternative]
    nutrition_groups: list[Literal['staple', 'protein', 'vegetable']]
    no_fire: bool
    no_cooking_water: bool
    cooking_water_ml: Annotated[JsonNumber, Field(ge=0)] | None


class PlanStockTotal(_Response):
    stock_id: RecipeId
    stock_name: str
    expires_on: date | None
    quantity: Annotated[int, Field(gt=0)] | None
    unit_code: str | None
    calculation_status: Literal['verified', 'unknown']


class PlanShortage(_Response):
    kind: Literal['stock', 'ingredient', 'recipe']
    stock_id: RecipeId | None
    stock_name: str | None
    expires_on: date | None
    missing_quantity: Annotated[JsonNumber, Field(ge=0)] | None
    unit_code: str | None
    calculation_status: Literal['verified', 'unknown']
    message: str


class PlanWater(MealWater):
    cooking_required_ml: Annotated[JsonNumber, Field(ge=0)] | None
    cooking_known_ml: Annotated[JsonNumber, Field(ge=0)]


class BabyStock(_Response):
    subcategory_code: str
    quantity: Annotated[int, Field(ge=0)] | None
    unit_code: str | None


class UnfilledSlot(_Response):
    day: Day
    meal: Meal
    reason_code: str


class ThreeDayMealResponse(_Response):
    status: Literal['success', 'partial', 'not_found']
    plan_id: RecipeId
    mode: Mode
    requested_meals: Annotated[int, Field(ge=9, le=9)]
    planned_meals: Annotated[int, Field(ge=0, le=9)]
    member_count: Annotated[int, Field(ge=0)]
    meals: Annotated[list[PlannedMeal], Field(max_length=9)]
    stock_usage_totals: list[PlanStockTotal]
    shortages: list[PlanShortage]
    water: PlanWater
    baby_stocks: list[BabyStock] | None
    unfilled_slots: Annotated[list[UnfilledSlot], Field(max_length=9)]
    message: str

    @model_validator(mode='after')
    def all_nine_slots(self):
        filled = [(m.day, m.meal) for m in self.meals]
        empty = [(m.day, m.meal) for m in self.unfilled_slots]
        expected = {(d, m) for d in (1, 2, 3) for m in ('breakfast', 'lunch', 'dinner')}
        if self.planned_meals != len(filled) or len(filled + empty) != 9 or set(filled + empty) != expected:
            raise ValueError('Filled and unfilled slots must cover nine slots exactly once')
        status = 'success' if len(filled) == 9 else ('partial' if filled else 'not_found')
        if self.status != status or len({m.suggestion_id for m in self.meals}) != len(self.meals):
            raise ValueError('Status and one-meal suggestion IDs must match the saved meals')
        return self
