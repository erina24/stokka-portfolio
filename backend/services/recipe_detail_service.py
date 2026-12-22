"""Recipe master detail (API §7-5), independent of proposal data/public JSON.

Recipes are shared masters: this service does not read household/stock/plan data.
The future public boundary owns authentication and safe HTTP error translation.
"""

from dataclasses import dataclass

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Recipe
from schemas.recipe_search import RecipeId, RecipeSearchAlternative, RecipeSearchRecipe
from services.recipe_search_service import load_recipe_alternatives, load_recipe_masters


_RECIPE_ID = TypeAdapter(RecipeId)


@dataclass(frozen=True)
class RecipeMasterDetail:
    """Existing internal master types, not the future public response schema.

    Quantities/water are for the registered servings. Steps retain DB array order
    without rewriting their text. Direct alternatives are metadata, not adopted
    dishes or a suggestion snapshot. No recursive alternatives are included.
    """

    recipe: RecipeSearchRecipe
    alternatives: tuple[RecipeSearchRecipe, ...]
    alternative_relations: tuple[RecipeSearchAlternative, ...]


class RecipeDetailService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, recipe_id: str) -> RecipeMasterDetail | None:
        """Return None only for a valid ID absent at the first lookup.

        ID validation reuses the internal positive-bigint-string contract, not a
        decision about public URL 422/404. No coercion/code lookup, writes, cache,
        transaction control, quantity scaling or error-to-empty fallback. The
        caller owns the transaction and whole-read snapshot consistency. Changes
        that remove a recipe during retrieval fail instead of dropping content.
        """
        numeric_id = int(_RECIPE_ID.validate_python(recipe_id, strict=True))
        with self.db.no_autoflush:
            if self.db.scalar(select(Recipe.id).where(Recipe.id == numeric_id)) is None:
                return None
            relations = load_recipe_alternatives(self.db, [numeric_id])
            ids = {numeric_id} | {int(relation.alternative_recipe_id) for relation in relations}
            recipes = load_recipe_masters(self.db, ids)
            by_id = {recipe.id: recipe for recipe in recipes}
            return RecipeMasterDetail(
                recipe=by_id[recipe_id],
                alternatives=tuple(recipe for recipe in recipes if recipe.id != recipe_id),
                alternative_relations=tuple(relations),
            )
