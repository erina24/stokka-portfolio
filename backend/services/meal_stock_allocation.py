"""Internal material and consumption calculations, not public JSON or stock updates.

The caller supplies verified recipes, disjoint main/alternative portion factors,
and household-authorized, usable stock amounts in their verified units. Raw DB
stock selection, expiry eligibility (including estimated dates), package/content
conversion and bulk-level conversion remain outside this module. Unknown amounts
carry a reason; no conversion or final rounding is inferred here. The caller may
explicitly enable the agreed integer ceiling for can/bottle/pack/piece/bag/meal consumption.

Ingredient allocations remain provisional Decimal MATERIAL amounts. Separate
stock_usage_totals carry physical consumption after enabled package rounding.
Today candidates get independent ledgers; a
plan shares one ledger in the caller's meal/dish order. Unknown allocations block
later claims against the same subcategory rather than pretending stock was unused.
Known shortfalls retain their provisional allocations; menu replacement and the
decision to adopt a partial meal belong to the caller.

The whole pipeline uses local precision 28 / ROUND_HALF_EVEN as in #76 / #86.
Scaling retains #86's provisional repeating-decimal behavior. Ledger arithmetic
reports an unknown allocation on inexact ledger operations rather than silently losing stock. No
global Decimal context, input models, database or process-global state is changed.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, Inexact, ROUND_CEILING, ROUND_HALF_EVEN, localcontext

from schemas.recipe_search import RecipeSearchRecipe
from services.meal_calculations import calculate_shortage, sum_amounts, total_portions
from services.recipe_ingredient_scaling import scale_recipe_cooking_water_ml, scale_recipe_ingredient_amount


@dataclass(frozen=True)
class AvailableStock:
    """A caller-verified usable amount, not a raw count/bulk database record.

    A confirmed count=0/bulk=empty may be normalized to zero by the caller.
    Other unconverted quantities must be None with an explicit unknown_reason.
    A nonzero amount with no unit/date cannot be allocated automatically.
    """

    stock_id: str
    category_minor_code: str | None
    unit_code: str | None
    available_amount: Decimal | None
    expires_on: date | None
    unknown_reason: str | None = None

    def __post_init__(self):
        sid = self.stock_id
        if not isinstance(sid, str):
            raise TypeError("stock_id must be a string")
        if (not sid.isascii() or not sid.isdecimal() or len(sid) > 19
                or sid.startswith("0") or int(sid) > 9223372036854775807):
            raise ValueError("stock_id must be a positive bigint string")
        for value in (self.category_minor_code, self.unit_code, self.unknown_reason):
            if value is not None:
                if not isinstance(value, str):
                    raise TypeError("Codes and unknown reasons must be strings or None")
                if not value.strip():
                    raise ValueError("Codes and unknown reasons must not be blank")
        amount = self.available_amount
        if amount is None:
            if self.unknown_reason is None:
                raise ValueError("Unknown stock amount requires a reason")
        else:
            if not isinstance(amount, Decimal):
                raise TypeError("available_amount must be Decimal or None")
            if not amount.is_finite() or amount < 0:
                raise ValueError("available_amount must be finite and nonnegative")
            if self.unknown_reason is not None:
                raise ValueError("Known amount must not carry an unknown amount reason")
        if self.expires_on is not None and type(self.expires_on) is not date:
            raise TypeError("expires_on must be a date or None")


@dataclass(frozen=True)
class DishRequest:
    recipe: RecipeSearchRecipe
    portion_factors: tuple[Decimal, ...]

    def __post_init__(self):
        if not isinstance(self.recipe, RecipeSearchRecipe) or not isinstance(self.portion_factors, tuple):
            raise TypeError("DishRequest requires a registered recipe and a tuple of portion factors")


@dataclass(frozen=True)
class MealRequest:
    # Main and any already selected alternatives. Assignment/dislike checks are upstream.
    dishes: tuple[DishRequest, ...]

    def __post_init__(self):
        if not isinstance(self.dishes, tuple) or any(not isinstance(d, DishRequest) for d in self.dishes):
            raise TypeError("dishes must be a tuple of DishRequest values")


@dataclass(frozen=True)
class AllocationIssue:
    # Internal diagnostic codes, not HTTP errors or public reason-code enums.
    code: str
    stock_id: str | None = None
    reason: str | None = None
    # Diagnostic provenance only; never changes allocation or persisted quantities.
    causes: tuple["AllocationIssue", ...] = ()


@dataclass(frozen=True)
class StockUse:
    stock_id: str
    unit_code: str
    amount: Decimal


@dataclass(frozen=True)
class IngredientCalculation:
    ingredient_id: str
    name: str
    from_stock: bool
    unit_code: str | None
    required_amount: Decimal | None
    allocated_amount: Decimal | None
    shortage_amount: Decimal | None
    stock_uses: tuple[StockUse, ...]
    issues: tuple[AllocationIssue, ...]


@dataclass(frozen=True)
class DishCalculation:
    recipe_id: str
    target_portions: Decimal
    cooking_water_ml: Decimal
    ingredients: tuple[IngredientCalculation, ...]


@dataclass(frozen=True)
class MealCalculation:
    dishes: tuple[DishCalculation, ...]
    cooking_water_ml: Decimal
    # Consumption in the normalized stock unit. Ingredient uses remain material
    # amounts; explicitly enabled package units discard opened remainders here.
    stock_usage_totals: tuple[StockUse, ...] = ()

    @property
    def allocation_resolved(self) -> bool:
        """All stock demands are calculable; this does NOT mean no shortages."""
        return all(not i.issues for d in self.dishes for i in d.ingredients)


@dataclass(frozen=True)
class PlanCalculation:
    meals: tuple[MealCalculation, ...]
    cooking_water_ml: Decimal
    stock_usage_totals: tuple[StockUse, ...]

    @property
    def allocation_resolved(self) -> bool:
        return all(m.allocation_resolved for m in self.meals)


def _snapshot(values, expected_type):
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise TypeError("Expected an iterable of calculation inputs")
    result = tuple(values)
    if any(not isinstance(value, expected_type) for value in result):
        raise TypeError("Unexpected calculation input type")
    return result


class _Ledger:
    def __init__(self, stocks: tuple[AvailableStock, ...], whole_package_units: frozenset[str]):
        if len({s.stock_id for s in stocks}) != len(stocks):
            raise ValueError("Duplicate stock IDs would double-count inventory")
        self.stocks = stocks
        self.remaining = {s.stock_id: s.available_amount for s in stocks}
        self.used: dict[str, Decimal] = {}
        self.blocked: dict[str | None, tuple[AllocationIssue, ...]] = {}
        self.whole_package_units = whole_package_units
        for stock in stocks:
            if stock.unit_code in whole_package_units and stock.available_amount is not None \
                    and stock.available_amount != stock.available_amount.to_integral_value():
                raise ValueError("Package inventory must be a known integer count")

    def finish_meal(self, before: dict[str, Decimal]) -> tuple[StockUse, ...]:
        uses = []
        for stock in self.stocks:
            amount = self.used.get(stock.stock_id, Decimal('0')) - before.get(stock.stock_id, Decimal('0'))
            if not amount:
                continue
            consumed = amount.to_integral_value(rounding=ROUND_CEILING) if stock.unit_code in self.whole_package_units else amount
            # Sum main/alternative uses within this meal before opening packages.
            # The discarded fraction cannot fund a subsequent meal.
            self.remaining[stock.stock_id] -= consumed - amount
            self.used[stock.stock_id] += consumed - amount
            uses.append(StockUse(stock.stock_id, stock.unit_code, consumed))
        return tuple(sorted(uses, key=lambda use: int(use.stock_id)))

    def allocate(self, category, unit, required):
        if required == 0:
            return Decimal("0"), Decimal("0"), (), ()
        issues = []
        if required is None:
            issues.append(AllocationIssue("MATERIAL_AMOUNT_UNKNOWN"))
        if unit is None:
            issues.append(AllocationIssue("MATERIAL_UNIT_UNKNOWN"))
        if category in self.blocked:
            issues.append(AllocationIssue("PRIOR_ALLOCATION_UNKNOWN", causes=self.blocked[category]))
        matching = [s for s in self.stocks if s.category_minor_code == category
                    and self.remaining[s.stock_id] != 0]
        for stock in matching:
            if self.remaining[stock.stock_id] is None:
                issues.append(AllocationIssue("STOCK_AMOUNT_UNKNOWN", stock.stock_id, stock.unknown_reason))
            elif stock.unit_code is None:
                issues.append(AllocationIssue("STOCK_UNIT_UNKNOWN", stock.stock_id))
            elif unit is not None and stock.unit_code != unit:
                issues.append(AllocationIssue("UNIT_MISMATCH", stock.stock_id))
            if stock.expires_on is None:
                issues.append(AllocationIssue("EXPIRY_ORDER_UNKNOWN", stock.stock_id))
        if issues:
            self.blocked.setdefault(category, tuple(issues))
            return None, None, (), tuple(issues)

        # Stage the whole ingredient allocation: an inexact subtraction must not
        # leave earlier lots reserved or erase a tiny remaining amount.
        pending = required
        uses = []
        updates = {}
        try:
            with localcontext() as context:
                context.traps[Inexact] = True
                for stock in sorted(matching, key=lambda s: (s.expires_on, int(s.stock_id))):
                    if pending == 0:
                        break
                    amount = min(pending, self.remaining[stock.stock_id])
                    updates[stock.stock_id] = (
                        self.remaining[stock.stock_id] - amount,
                        self.used.get(stock.stock_id, Decimal("0")) + amount,
                    )
                    pending -= amount
                    uses.append(StockUse(stock.stock_id, unit, amount))
                allocated = sum_amounts(use.amount for use in uses)
                shortage = calculate_shortage(required, allocated)
        except Inexact:
            issues = (AllocationIssue("ALLOCATION_PRECISION_UNKNOWN"),)
            self.blocked.setdefault(category, issues)
            return None, None, (), issues
        for sid, (remaining, used) in updates.items():
            self.remaining[sid] = remaining
            self.used[sid] = used
        return allocated, shortage, tuple(uses), ()


def _meal(request: MealRequest, ledger: _Ledger) -> MealCalculation:
    before = ledger.used.copy()
    dishes = []
    for dish in request.dishes:
        # Revalidate even if a caller changed a mutable Pydantic recipe after retrieval.
        recipe = RecipeSearchRecipe.model_validate(dish.recipe.model_dump())
        if len({i.id for i in recipe.ingredients}) != len(recipe.ingredients):
            raise ValueError("Duplicate registered ingredient IDs")
        portions = total_portions(dish.portion_factors)
        water = scale_recipe_cooking_water_ml(recipe.cooking_water_ml, recipe.servings, portions)
        ingredients = []
        for ingredient in recipe.ingredients:
            required = scale_recipe_ingredient_amount(ingredient.amount, recipe.servings, portions)
            if ingredient.from_stock:
                allocated, shortage, uses, issues = ledger.allocate(
                    ingredient.category_minor_code, ingredient.unit_code, required,
                )
            else:
                allocated, shortage, uses, issues = None, None, (), ()
            ingredients.append(IngredientCalculation(
                ingredient.id, ingredient.name, ingredient.from_stock, ingredient.unit_code,
                required, allocated, shortage, uses, issues,
            ))
        dishes.append(DishCalculation(recipe.id, portions, water, tuple(ingredients)))
    return MealCalculation(tuple(dishes), sum_amounts(d.cooking_water_ml for d in dishes), ledger.finish_meal(before))


def calculate_today(
    candidates: Iterable[MealRequest], stocks: Iterable[AvailableStock],
    *, whole_package_units: frozenset[str] = frozenset(),
) -> tuple[MealCalculation, ...]:
    """Calculate each alternative candidate against its own copy of the stock."""
    candidates = _snapshot(candidates, MealRequest)
    stocks = _snapshot(stocks, AvailableStock)
    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
        return tuple(_meal(candidate, _Ledger(stocks, whole_package_units)) for candidate in candidates)


def calculate_plan(meals: Iterable[MealRequest], stocks: Iterable[AvailableStock], *,
                   whole_package_units: frozenset[str] = frozenset()) -> PlanCalculation:
    """Calculate in the supplied meal order, sharing only this call's ledger.

    Slot counts, recipe acquisition/eligibility and member assignments are not
    chosen here. Totals include known provisional allocations only; inspect
    allocation_resolved and all ingredient diagnostics before adopting a plan.
    Cooking-water totals are not added to the separate three-day water reference.
    """
    meals = _snapshot(meals, MealRequest)
    stocks = _snapshot(stocks, AvailableStock)
    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
        ledger = _Ledger(stocks, whole_package_units)
        results = tuple(_meal(meal, ledger) for meal in meals)
        totals = tuple(StockUse(s.stock_id, s.unit_code, ledger.used[s.stock_id])
                       for s in sorted(stocks, key=lambda s: int(s.stock_id)) if s.stock_id in ledger.used)
        return PlanCalculation(results, sum_amounts(m.cooking_water_ml for m in results), totals)
