"""Read DB recipe candidates and their registered direct alternatives (Issue #20).

Reuses the caller's Session without writes, transaction control, cache or fallback
data. DB/data-validation failures propagate, distinct from a successful empty
result. Household authentication, usable-stock selection, dislikes, ranking,
quantity allocation and alternative adoption belong to subsequent orchestration.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Category, FoodTag, Recipe, RecipeAlternative, RecipeIngredient, RecipeTag, Subcategory, Unit
from schemas.recipe_search import (
    RecipeSearchAlternative,
    RecipeSearchCriteria,
    RecipeSearchIngredient,
    RecipeSearchRecipe,
    RecipeSearchResult,
    RecipeSearchTag,
)


def load_recipe_alternatives(db: Session, ids: set[int] | list[int]) -> list[RecipeSearchAlternative]:
    """Shared direct-relation projection. No recursive/eligibility policy."""
    with db.no_autoflush:
        return [RecipeSearchAlternative(
            recipe_id=str(row.recipe_id), alternative_recipe_id=str(row.alternative_recipe_id),
            dislike_tag_code=row.dislike_tag_code,
        ) for row in db.execute(
            select(RecipeAlternative.recipe_id, RecipeAlternative.alternative_recipe_id,
                   RecipeAlternative.dislike_tag_code)
            .where(RecipeAlternative.recipe_id.in_(ids))
            .order_by(RecipeAlternative.recipe_id, RecipeAlternative.alternative_recipe_id)
        )]


def load_recipe_masters(db: Session, ids: set[int]) -> list[RecipeSearchRecipe]:
    """Shared column projection for search/detail; retain Decimal/NULL/text.

    Caller owns transactions. Separate SELECTs do not establish a common snapshot;
    missing requested recipes fail instead of silently returning partial data.
    """
    with db.no_autoflush:
        rows = db.execute(select(
            Recipe.id, Recipe.code, Recipe.name, Recipe.servings, Recipe.cook_minutes, Recipe.steps,
            Recipe.can_be_main_meal, Recipe.cooking_method, Recipe.uses_fire, Recipe.uses_microwave,
            Recipe.uses_cooking_water, Recipe.cooking_water_ml,
            Recipe.has_staple, Recipe.has_protein, Recipe.has_vegetable,
            Recipe.note,
        ).where(Recipe.id.in_(ids)).order_by(Recipe.id)).mappings().all()
        if {row["id"] for row in rows} != ids:
            raise ValueError("Recipe search data changed during retrieval; no partial result is returned")

        ingredients = {recipe_id: [] for recipe_id in ids}
        ingredient_rows = db.execute(
            select(RecipeIngredient.recipe_id, RecipeIngredient.id, RecipeIngredient.name,
                   RecipeIngredient.from_stock, Category.code.label("category_major_code"),
                   Subcategory.code.label("category_minor_code"), RecipeIngredient.amount,
                   Unit.code.label("unit_code"))
            .outerjoin(Category, RecipeIngredient.category_id == Category.id)
            .outerjoin(Subcategory, RecipeIngredient.subcategory_id == Subcategory.id)
            .outerjoin(Unit, RecipeIngredient.unit_id == Unit.id)
            .where(RecipeIngredient.recipe_id.in_(ids))
            .order_by(RecipeIngredient.recipe_id, RecipeIngredient.id)
        ).mappings()
        for row in ingredient_rows:
            values = dict(row)
            recipe_id = values.pop("recipe_id")
            values["id"] = str(values["id"])
            ingredients[recipe_id].append(RecipeSearchIngredient.model_validate(values))

        tags = {recipe_id: [] for recipe_id in ids}
        for row in db.execute(
            select(RecipeTag.recipe_id, FoodTag.code, FoodTag.name, FoodTag.kind, FoodTag.group_code)
            .join(FoodTag, RecipeTag.tag_code == FoodTag.code)
            .where(RecipeTag.recipe_id.in_(ids))
            .order_by(RecipeTag.recipe_id, FoodTag.sort_order, FoodTag.code)
        ).mappings():
            tags[row["recipe_id"]].append(RecipeSearchTag(
                code=row["code"], name=row["name"], kind=row["kind"], group_code=row["group_code"],
            ))

        recipes = [RecipeSearchRecipe(
            **(dict(row) | {"id": str(row["id"])}), ingredients=ingredients[row["id"]], tags=tags[row["id"]],
        ) for row in rows]
        return recipes


class RecipeSearchService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def search(self, criteria: RecipeSearchCriteria) -> RecipeSearchResult:
        # A SELECT must not flush any pending caller-owned ORM changes.
        with self.db.no_autoflush:
            return self._search(criteria)

    def _search(self, criteria: RecipeSearchCriteria) -> RecipeSearchResult:
        matching_ingredient = (
            select(RecipeIngredient.id)
            .join(Subcategory, RecipeIngredient.subcategory_id == Subcategory.id)
            .where(RecipeIngredient.recipe_id == Recipe.id, RecipeIngredient.from_stock.is_(True),
                   Subcategory.code.in_(criteria.stock_subcategory_codes))
            .exists()
        )
        candidates = select(Recipe.id).where(Recipe.can_be_main_meal.is_(True), matching_ingredient)
        if criteria.mode == "no_fire":
            candidates = candidates.where(Recipe.uses_fire.is_(False), Recipe.uses_microwave.is_(False))
        elif criteria.mode == "no_cooking_water":
            candidates = candidates.where(Recipe.uses_cooking_water.is_(False))
        if criteria.cooking_time_minutes is not None:
            candidates = candidates.where(Recipe.cook_minutes <= criteria.cooking_time_minutes)
        # Stable enumeration only: no agreed business ranking or result limit yet.
        candidate_ids = list(self.db.scalars(candidates.order_by(Recipe.id)))
        if not candidate_ids:
            return RecipeSearchResult(candidate_ids=[], recipes=[], alternative_relations=[])

        relations = load_recipe_alternatives(self.db, candidate_ids)
        # Load direct alternatives only; no recursion or new equipment policy.
        ids = set(candidate_ids) | {int(relation.alternative_recipe_id) for relation in relations}
        recipes = load_recipe_masters(self.db, ids)
        candidate_id_strings = [str(recipe_id) for recipe_id in candidate_ids]
        candidate_id_set = set(candidate_id_strings)
        stock_codes = set(criteria.stock_subcategory_codes)
        # Recheck the assembled result, not another DB read. This guarantees that
        # returned main candidates satisfy these predicates, not a common snapshot
        # for all SELECTs or the DB's latest state. Alternatives remain metadata.
        for recipe in recipes:
            if recipe.id not in candidate_id_set:
                continue
            if (
                not recipe.can_be_main_meal
                or not any(i.from_stock and i.category_minor_code in stock_codes for i in recipe.ingredients)
                or (criteria.mode == "no_fire" and (recipe.uses_fire or recipe.uses_microwave))
                or (criteria.mode == "no_cooking_water" and recipe.uses_cooking_water)
                or (criteria.cooking_time_minutes is not None and recipe.cook_minutes > criteria.cooking_time_minutes)
            ):
                raise ValueError("Recipe search data changed during retrieval; candidate no longer matches search criteria")
        if criteria.cooking_time_minutes is not None:
            # All returned IDs can be chosen by the Agent, including direct
            # alternatives. Keep over-limit recipes and relation IDs out of the
            # Tool result instead of asking the model to ignore them.
            recipes = [r for r in recipes if r.cook_minutes <= criteria.cooking_time_minutes]
            eligible_ids = {r.id for r in recipes}
            relations = [r for r in relations if r.alternative_recipe_id in eligible_ids]
        return RecipeSearchResult(candidate_ids=candidate_id_strings,
                                  recipes=recipes, alternative_relations=relations)
