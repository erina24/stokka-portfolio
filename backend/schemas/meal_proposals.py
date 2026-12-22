"""Internal persistence data (DB design §§4-13–4-15), not public API JSON.

Only representable, already business-validated selections belong here. No
allocation/packaging conversion or final cooking-water rounding is performed.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from schemas.recipe_search import RecipeId
from schemas.meal_suggestions import AgeGroupCounts


Meal = Literal["breakfast", "lunch", "dinner"]
Kind = Literal["today", "three_days"]
Mode = Literal["normal", "no_fire", "no_cooking_water"]
Status = Literal["success", "partial", "not_found"]
Servings = Annotated[Decimal, Field(gt=0, le=Decimal("999.9"), decimal_places=1)]
Day = Annotated[int, Field(ge=1, le=3)]


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False,
                              revalidate_instances="always")


class _Alternative(_Data):
    recipe_id: RecipeId
    servings: Servings
    display_reason: Annotated[str, Field(max_length=50)]


class MealAlternativeToSave(_Alternative):
    member_ids: Annotated[tuple[RecipeId, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_members(self):
        if len(set(self.member_ids)) != len(self.member_ids):
            raise ValueError("alternative member IDs must not repeat")
        return self


class SavedMealAlternative(_Alternative):
    # Existing DB CASCADE can remove members later. Do not fabricate replacements
    # or silently change stored servings. Family-change invalidation is separate.
    member_ids: tuple[RecipeId, ...]
    age_group_counts: AgeGroupCounts | None = None


class SnapshotAdditionalIngredient(_Data):
    name: str
    quantity_text: str | None


class SnapshotShortage(_Data):
    # Display-only material shortage, never an authoritative packaging deduction.
    name: str
    missing_quantity: Annotated[Decimal, Field(ge=0)] | None
    unit_code: str | None
    calculation_status: Literal['verified', 'unknown']

    @model_validator(mode='after')
    def amount_status(self):
        if (self.missing_quantity is None) != (self.calculation_status == 'unknown'):
            raise ValueError('Unknown shortage requires null amount')
        return self


class CalculationSnapshot(_Data):
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    member_ids: tuple[RecipeId, ...]
    additional_ingredients: tuple[SnapshotAdditionalIngredient, ...]
    shortages: tuple[SnapshotShortage, ...]
    # Keep per-meal Decimal precision; the plan total is rounded only after sum.
    cooking_water_ml: Annotated[Decimal, Field(ge=0)] | None

    @model_validator(mode='after')
    def unique_members(self):
        if len(set(self.member_ids)) != len(self.member_ids):
            raise ValueError('Snapshot member IDs must not repeat')
        return self


class SnapshotAlternativeAudience(_Data):
    # New proposals aggregate each alternative ID once. Legacy split rows stay v1.
    recipe_id: RecipeId
    age_group_counts: AgeGroupCounts

    @model_validator(mode='after')
    def positive_audience(self):
        if sum(self.age_group_counts.model_dump().values()) == 0:
            raise ValueError('A selected alternative requires recipients')
        return self


class CalculationSnapshotV2(CalculationSnapshot):
    schema_version: Annotated[int, Field(strict=True, ge=2, le=2)]
    age_group_counts: AgeGroupCounts
    alternatives: tuple[SnapshotAlternativeAudience, ...]

    @model_validator(mode='after')
    def audience_structure(self):
        if sum(self.age_group_counts.model_dump().values()) == 0:
            raise ValueError('A selected main requires recipients')
        if len({a.recipe_id for a in self.alternatives}) != len(self.alternatives):
            raise ValueError('Snapshot alternative IDs must not repeat')
        return self


StoredCalculationSnapshot = CalculationSnapshot | CalculationSnapshotV2


class _Item(_Data):
    recipe_id: RecipeId
    servings: Servings
    rank: Annotated[int, Field(ge=1, le=3)] | None = None
    day: Day | None = None
    meal: Meal | None = None
    reason: Annotated[str, Field(max_length=100)] | None = None

    @model_validator(mode="after")
    def rank_or_slot(self):
        if (self.day is None) != (self.meal is None) or (self.rank is None) == (self.day is None):
            raise ValueError("item requires either rank or a complete day/meal pair")
        return self


class _StockUse(_Data):
    stock_version: Annotated[int, Field(ge=1)]
    stock_name: str
    quantity: Annotated[int, Field(ge=1, le=2147483647)] | None
    calculation_status: Literal['verified', 'unknown']
    expires_on: date | None
    expiry_precision: Literal['day', 'month'] | None
    unit_id: RecipeId | None

    @model_validator(mode='after')
    def quantity_agrees_with_status(self):
        if (self.quantity is None) != (self.calculation_status == 'unknown'):
            raise ValueError('Unknown use requires null quantity; verified use requires an integer quantity')
        return self


class StockUseToSave(_StockUse):
    stock_id: RecipeId


class SavedStockUse(_StockUse):
    stock_id: RecipeId | None
    stock_version: Annotated[int, Field(ge=1)] | None
    expected_stock_version: Annotated[int, Field(ge=1)] | None = None


class MealItemToSave(_Item):
    calculation_snapshot: StoredCalculationSnapshot | None = None
    alternatives: tuple[MealAlternativeToSave, ...] = ()
    stock_uses: tuple[StockUseToSave, ...] = ()

    @model_validator(mode='after')
    def unique_stocks(self):
        if len({use.stock_id for use in self.stock_uses}) != len(self.stock_uses):
            raise ValueError('Combine physical stock consumption within one meal')
        snapshot = self.calculation_snapshot
        if isinstance(snapshot, CalculationSnapshotV2):
            audiences = {a.recipe_id: a.age_group_counts for a in snapshot.alternatives}
            if len(audiences) != len(self.alternatives) or set(audiences) != {a.recipe_id for a in self.alternatives}:
                raise ValueError('Snapshot alternative audiences must match saved dishes')
            if sum(snapshot.age_group_counts.model_dump().values()) != len(snapshot.member_ids):
                raise ValueError('Main counts must match proposal-time recipients')
            for alt in self.alternatives:
                if sum(audiences[alt.recipe_id].model_dump().values()) != len(alt.member_ids):
                    raise ValueError('Alternative counts must match proposal-time recipients')
        return self


class SavedMealSuggestion(_Item):
    age_group_counts: AgeGroupCounts | None = None
    calculation_snapshot: StoredCalculationSnapshot | None = None
    suggestion_id: RecipeId
    plan_id: RecipeId
    alternatives: tuple[SavedMealAlternative, ...]
    stock_uses: tuple[SavedStockUse, ...] = ()


class MealUnfilledSlot(_Data):
    day: Day
    meal: Meal
    # The full reason-code vocabulary is not agreed; use only DB format/length.
    reason_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z_]*$", min_length=1, max_length=30)]


class _Plan(_Data):
    kind: Kind
    mode: Mode
    status: Status
    message: Annotated[str, Field(max_length=200)] | None = None
    cooking_water_ml: Annotated[int, Field(ge=0, le=2147483647)] | None = None
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def timezone_required(self):
        if self.expires_at is not None and self.expires_at.utcoffset() is None:
            raise ValueError("expires_at requires a timezone; no default lifetime is inferred")
        return self


class MealProposalToSave(_Plan):
    items: tuple[MealItemToSave, ...]
    unfilled_slots: tuple[MealUnfilledSlot, ...] = ()

    @model_validator(mode="after")
    def consistent_structure(self):
        if (self.status == "not_found") != (not self.items):
            raise ValueError("not_found must have no items; other states require items")
        if self.kind == "today":
            ranks = [item.rank for item in self.items]
            if len(ranks) > 3 or None in ranks or len(set(ranks)) != len(ranks) or self.unfilled_slots:
                raise ValueError("today requires at most three unique ranks and no unfilled slots")
        else:
            if any(item.rank is not None for item in self.items):
                raise ValueError("three_days requires day/meal slots, not ranks")
            filled = [(item.day, item.meal) for item in self.items]
            unfilled = [(slot.day, slot.meal) for slot in self.unfilled_slots]
            expected = {(day, meal) for day in range(1, 4) for meal in ("breakfast", "lunch", "dinner")}
            combined = filled + unfilled
            if len(combined) != 9 or len(set(combined)) != 9 or set(combined) != expected:
                raise ValueError("filled and unfilled slots must cover the nine meals exactly once")
            if (self.status == "success") != (len(filled) == 9):
                raise ValueError("three_days success requires nine meals; partial requires one to eight")
        return self


class SavedMealProposal(_Plan):
    plan_id: RecipeId
    created_at: datetime
    requested_meals: int | None
    planned_meals: int | None
    items: tuple[SavedMealSuggestion, ...]
    unfilled_slots: tuple[MealUnfilledSlot, ...]
