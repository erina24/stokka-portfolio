"""Issue #20: scale registered ingredient amounts and cooking water (DB §§4-11, 4-12).

Amounts and the caller's aggregated portion factors use Decimal. Age masters,
portion aggregation, shortages and stock totals belong to other components
(calculation foundations in PR #76); this module does not duplicate them.
No database or unit/package/bulk conversion is performed. Both registered
ingredient amounts and cooking_water_ml are for recipes.servings people.

Internal precision is provisionally 28 significant digits, with Decimal's
default ROUND_HALF_EVEN for non-exact arithmetic, in a fresh local context.
Repeating decimals cannot be represented exactly; multiplication precedes
division to avoid first rounding an intermediate one-person amount. There is
no two-decimal quantization or package rounding. Final display/stock-deduction
rounding remains undecided. The caller's context, traps and flags are unchanged.

Calculation foundations (#76) use the caller's Decimal context. The caller must
wrap the whole pipeline (portion aggregation, scaling, totals and shortages) in
localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)). This helper protects only
its own multiplication/division; it cannot protect later arithmetic outside that
block or recover precision already lost before the call. No global setting is
changed. Precision 28 is provisional, not exact rational arithmetic: repeating
decimals and operations exceeding 28 significant digits can still round, and
larger future inputs/aggregates require another precision review.
"""

from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from typing import overload


@overload
def scale_recipe_ingredient_amount(amount: Decimal, recipe_servings: int, target_portions: Decimal) -> Decimal:
    ...


@overload
def scale_recipe_ingredient_amount(amount: None, recipe_servings: int, target_portions: Decimal) -> None:
    ...


def scale_recipe_ingredient_amount(
    amount: Decimal | None,
    recipe_servings: int,
    target_portions: Decimal,
) -> Decimal | None:
    """Return amount * target_portions / recipe_servings in the original unit.

    recipe_servings is the positive integer basis stored on the recipe, not
    the family's head count. target_portions is an already aggregated factor
    total (e.g. 4.4); this function neither selects members nor sums age factors.
    Unknown amount stays None even for zero portions. Invalid other arguments
    still raise TypeError/ValueError; errors are not unknown quantities or HTTP
    contracts. Numeric bounds/scale at DB/API entry are outside this helper.
    """
    if not isinstance(recipe_servings, int) or isinstance(recipe_servings, bool):
        raise TypeError("recipe_servings must be an integer")
    if recipe_servings <= 0:
        raise ValueError("recipe_servings must be positive")

    for field, value in (("target_portions", target_portions), ("amount", amount)):
        if field == "amount" and value is None:
            continue
        if not isinstance(value, Decimal):
            raise TypeError(f"{field} must be a Decimal value")
        if not value.is_finite() or value < 0:
            raise ValueError(f"{field} must be finite and nonnegative")
    if amount is None:
        return None

    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
        return amount * target_portions / Decimal(recipe_servings)


def scale_recipe_cooking_water_ml(
    cooking_water_ml: int,
    recipe_servings: int,
    target_portions: Decimal,
) -> Decimal:
    """Scale DB integer ml for registered servings using the same recipe formula.

    Keep fractional ml as Decimal; no final integer conversion or addition to the
    real-head-count three-day water reference. DB/API upper bounds are validated
    at their entry points, as with ingredient amounts. None is not a known zero.
    """
    if not isinstance(cooking_water_ml, int) or isinstance(cooking_water_ml, bool):
        raise TypeError("cooking_water_ml must be an integer")
    if cooking_water_ml < 0:
        raise ValueError("cooking_water_ml must be nonnegative")
    return scale_recipe_ingredient_amount(Decimal(cooking_water_ml), recipe_servings, target_portions)
