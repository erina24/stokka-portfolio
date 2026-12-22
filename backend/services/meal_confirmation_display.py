"""Paired display rows for NEW proposal snapshots, scoped to one candidate/meal.

Only unknown confirmations with a proven identical source/cause are grouped.
Ingredient demand, allocations and authoritative stock consumption are untouched.
Legacy snapshots lack cause metadata and must never be deduplicated on read.
"""

from collections.abc import Mapping

from schemas.meal_proposals import SnapshotAdditionalIngredient, SnapshotShortage
from schemas.recipe_search import RecipeSearchRecipe
from services.meal_display import format_shortage_quantity
from services.meal_stock_allocation import MealCalculation


_UNKNOWN = '量を確認し、調理後に残量を更新してください'
_STOCK_CAUSES = frozenset({'STOCK_AMOUNT_UNKNOWN', 'STOCK_UNIT_UNKNOWN',
                           'UNIT_MISMATCH', 'EXPIRY_ORDER_UNKNOWN'})


def _confirmation_key(ingredient, value):
    if not ingredient.name or ingredient.category_minor_code is None or ingredient.unit_code is None:
        return None
    roots = []
    for issue in value.issues:
        if issue.code == 'PRIOR_ALLOCATION_UNKNOWN':
            if not issue.causes:
                return None
            roots.extend(issue.causes)
        else:
            roots.append(issue)
    # Material-master unknowns, precision issues, and unexplained saved-quantity
    # unknowns cannot safely be equated across recipes. Retain separate notices.
    if not roots or any(i.code not in _STOCK_CAUSES or i.stock_id is None
                        or (i.code == 'STOCK_AMOUNT_UNKNOWN' and i.reason is None) for i in roots):
        return None
    return (ingredient.name, ingredient.category_minor_code, ingredient.unit_code,
            frozenset((i.code, i.stock_id, i.reason) for i in roots))


def build_ingredient_display(
    calculation: MealCalculation, recipes: Mapping[str, RecipeSearchRecipe],
    unknown_stock_ids: frozenset[str] | set[str], unit_names: Mapping[str, str],
) -> tuple[list[SnapshotAdditionalIngredient], list[SnapshotShortage]]:
    """Keep order and positional additional/shortage pairing, including known shortages."""
    additional, shortages, seen = [], [], set()
    for dish in calculation.dishes:
        ingredients = {i.id: i for i in recipes[dish.recipe_id].ingredients}
        for value in dish.ingredients:
            if not value.from_stock:
                continue
            ingredient = ingredients[value.ingredient_id]
            if value.issues or any(use.stock_id in unknown_stock_ids for use in value.stock_uses):
                key = _confirmation_key(ingredient, value)
                if key is not None:
                    if key in seen:
                        continue
                    seen.add(key)
                text, missing, status = _UNKNOWN, None, 'unknown'
            elif value.shortage_amount is not None and value.shortage_amount > 0:
                missing, status = value.shortage_amount, 'verified'
                text = format_shortage_quantity(missing, ingredient.unit_code, unit_names)
            else:
                continue
            additional.append(SnapshotAdditionalIngredient(name=value.name, quantity_text=text))
            shortages.append(SnapshotShortage(name=value.name, missing_quantity=missing,
                                              unit_code=ingredient.unit_code, calculation_status=status))
    return additional, shortages
