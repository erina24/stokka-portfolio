"""Internal DB search data, not the public API or Mastra transport contract.

Amounts and cooking_water_ml are for recipes.servings people. Unknown material
amounts/units stay None. Direct alternatives are fetched data, not approved
menu choices. Decimal's JSON transport representation is still to be agreed.
DB design v0.4: note and tag group_code are required keys with nullable values.
"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, AfterValidator, field_validator, model_validator


def _bigint_id(value: str) -> str:
    if int(value) > 9223372036854775807:
        raise ValueError("ID exceeds the DB bigint range")
    return value


RecipeId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]*$", max_length=19), AfterValidator(_bigint_id)]
SubcategoryCode = Annotated[str, StringConstraints(min_length=1, max_length=30)]


class _SearchData(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class RecipeSearchCriteria(_SearchData):
    """Caller supplies usable inventory subcategories after household authorization.

    Any stock ingredient match is sufficient. No codes means no candidates;
    unknown codes simply do not match. The optional time limit applies to main
    and alternative recipes; None preserves searches without a caller limit.
    No category enum, ranking or top-N policy.
    """

    stock_subcategory_codes: list[SubcategoryCode]
    mode: Literal["normal", "no_fire", "no_cooking_water"] = "normal"
    cooking_time_minutes: Annotated[int, Field(ge=0)] | None = None

    @field_validator("stock_subcategory_codes")
    @classmethod
    def reject_blank_codes(cls, codes: list[str]) -> list[str]:
        if any(not code.strip() for code in codes):
            raise ValueError("subcategory codes must not be blank")
        return codes


class RecipeSearchIngredient(_SearchData):
    id: RecipeId
    name: str
    from_stock: bool
    category_major_code: str | None
    category_minor_code: str | None
    amount: Annotated[Decimal, Field(gt=0)] | None
    unit_code: str | None

    @model_validator(mode="after")
    def stock_needs_subcategory(self):
        if self.from_stock and self.category_minor_code is None:
            raise ValueError("stock ingredient requires its registered subcategory")
        return self


class RecipeSearchTag(_SearchData):
    code: str
    name: str
    kind: Literal["ingredient", "flavor", "other"]
    group_code: str | None


class RecipeSearchRecipe(_SearchData):
    id: RecipeId
    code: str
    name: str
    servings: Annotated[int, Field(gt=0)]
    cook_minutes: Annotated[int, Field(ge=0)]
    steps: list[str]
    can_be_main_meal: bool
    cooking_method: str
    uses_fire: bool
    uses_microwave: bool
    uses_cooking_water: bool
    cooking_water_ml: Annotated[int, Field(ge=0)]
    has_staple: bool
    has_protein: bool
    has_vegetable: bool
    note: str | None
    ingredients: list[RecipeSearchIngredient]
    tags: list[RecipeSearchTag]


class RecipeSearchAlternative(_SearchData):
    recipe_id: RecipeId
    alternative_recipe_id: RecipeId
    dislike_tag_code: str | None


class RecipeSearchResult(_SearchData):
    # Only these IDs passed stock/main-meal/mode predicates. Ordering is not ranking.
    candidate_ids: list[RecipeId]
    # Union of candidates and their direct alternatives. Each recipe occurs once.
    recipes: list[RecipeSearchRecipe]
    alternative_relations: list[RecipeSearchAlternative]
