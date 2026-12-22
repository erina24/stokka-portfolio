"""Saved meal GET connection proposal, separate from generation POST JSON.

Only saved facts plus explicitly current recipe labels/attributes are projected.
No historical family total, water-stock capacity or baby-stock values are inferred.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from schemas.meal_proposals import Day, Meal, Mode
from schemas.meal_suggestions import _Response, AdditionalIngredient, AgeGroupCounts, JsonNumber
from schemas.meal_plans import UnfilledSlot
from schemas.recipe_detail import RecipeDetailShortage, RecipeDetailStockUse
from schemas.recipe_search import RecipeId


class SavedTodayQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SavedPlanQuery(SavedTodayQuery):
    mode: Mode = "normal"


class SavedStockUse(RecipeDetailStockUse):
    @model_validator(mode="after")
    def retain_unknown_quantity(self):
        if (self.quantity is None) != (self.calculation_status == "unknown"):
            raise ValueError("Unknown use must retain null quantity")
        return self


class SavedAlternative(_Response):
    recipe_id: RecipeId
    recipe_name: str
    servings: Annotated[JsonNumber, Field(gt=0)]
    member_ids: list[RecipeId]
    age_group_counts: AgeGroupCounts | None
    display_reason: str


class SavedMeal(_Response):
    suggestion_id: RecipeId
    recipe_id: RecipeId
    recipe_name: str
    servings: Annotated[JsonNumber, Field(gt=0)]
    age_group_counts: AgeGroupCounts | None
    cooking_minutes: Annotated[int, Field(ge=0)]
    reason: str | None
    nutrition_groups: list[Literal["staple", "protein", "vegetable"]]
    no_fire: bool
    no_cooking_water: bool
    member_ids: list[RecipeId] | None
    stock_uses: list[SavedStockUse]
    additional_ingredients: list[AdditionalIngredient] | None
    shortages: list[RecipeDetailShortage] | None
    cooking_water_ml: Annotated[JsonNumber, Field(ge=0)] | None
    alternatives: list[SavedAlternative]
    is_cooked: bool
    cooked_at: datetime | None
    snapshot_notice: str

    @model_validator(mode="after")
    def cooking_state_matches(self):
        if self.is_cooked != (self.cooked_at is not None):
            raise ValueError("Cooking state must match saved completion time")
        return self


class SavedTodayMeal(SavedMeal):
    rank: Annotated[int, Field(ge=1, le=3)]


class SavedPlannedMeal(SavedMeal):
    day: Day
    meal: Meal


class _SavedProposal(_Response):
    plan_id: RecipeId
    created_at: datetime
    expires_at: datetime | None
    message: str | None


class SavedTodayProposal(_SavedProposal):
    kind: Literal["today"]
    mode: Literal["normal"]
    status: Literal["success", "not_found"]
    suggestions: Annotated[list[SavedTodayMeal], Field(max_length=3)]

    @model_validator(mode="after")
    def candidate_structure(self):
        ranks = [m.rank for m in self.suggestions]
        ids = [m.suggestion_id for m in self.suggestions]
        if (self.status == "not_found") != (not ranks) or len(set(ranks)) != len(ranks) or len(set(ids)) != len(ids):
            raise ValueError("Saved candidate count/ranks/status must agree")
        return self


class SavedPlanProposal(_SavedProposal):
    kind: Literal["three_days"]
    mode: Mode
    status: Literal["success", "partial", "not_found"]
    # Keep NULL from old parent columns; do not invent saved metadata.
    requested_meals: Literal[9] | None
    planned_meals: Annotated[int, Field(ge=0, le=9)] | None
    cooking_water_ml: Annotated[int, Field(ge=0)] | None
    meals: Annotated[list[SavedPlannedMeal], Field(max_length=9)]
    unfilled_slots: Annotated[list[UnfilledSlot], Field(max_length=9)]

    @model_validator(mode="after")
    def saved_slots(self):
        filled = [(m.day, m.meal) for m in self.meals]
        unfilled = [(m.day, m.meal) for m in self.unfilled_slots]
        expected = {(d, m) for d in (1, 2, 3) for m in ("breakfast", "lunch", "dinner")}
        if len(filled + unfilled) != 9 or set(filled + unfilled) != expected:
            raise ValueError("Saved slots must cover nine meals without duplicates")
        status = "success" if len(filled) == 9 else ("partial" if filled else "not_found")
        if self.status != status or (self.planned_meals is not None and self.planned_meals != len(filled)):
            raise ValueError("Saved planned count/status must agree")
        if len({m.suggestion_id for m in self.meals}) != len(self.meals):
            raise ValueError("Saved suggestion IDs must be unique")
        return self


class SavedTodayResponse(_Response):
    status: Literal["saved", "not_created"]
    proposal: SavedTodayProposal | None

    @model_validator(mode="after")
    def saved_or_absent(self):
        if (self.status == "not_created") != (self.proposal is None):
            raise ValueError("Saved status requires a proposal; not_created requires null")
        return self


class SavedPlanResponse(_Response):
    status: Literal["saved", "not_created"]
    proposal: SavedPlanProposal | None

    @model_validator(mode="after")
    def saved_or_absent(self):
        if (self.status == "not_created") != (self.proposal is None):
            raise ValueError("Saved status requires a proposal; not_created requires null")
        return self
