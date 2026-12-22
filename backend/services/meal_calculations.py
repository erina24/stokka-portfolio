"""Issue #20: DB/AI-independent arithmetic for confirmed quantities.

Sources: API design §§3-1, 5-2, 7-4; DB design §§4-10c, 4-12.
These are internal Python helpers, not a public response schema or stock allocator.
Callers supply registered portion factors and amounts in the same verified unit.
No age/category masters, unit guessing, bulk-level conversion or rounding policy
are introduced here. None means unknown, rather than a confirmed zero.

Arithmetic uses the caller's Decimal context. Retain the default precision of 28
significant digits for current DB bounds; 999 * 999999.99 already needs 11 digits.
Lower precision can round results. These helpers do not change the context.
Recipe normalization and larger aggregates need a separate precision review.
"""

from collections.abc import Iterable
from decimal import Decimal


def _validate_amount(value: Decimal) -> None:
    if not isinstance(value, Decimal):
        raise TypeError("Amounts must be Decimal values")
    if not value.is_finite() or value < 0:
        raise ValueError("Amounts must be finite and nonnegative")


def _validate_count(value: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("Counts must be integers")
    if value < 0:
        raise ValueError("Counts must be nonnegative")


def total_portions(portions: Iterable[Decimal]) -> Decimal:
    """Sum the caller's age_groups.portion values; do not infer age groups."""
    total = Decimal("0")
    for portion in portions:
        _validate_amount(portion)
        total += portion
    return total


def calculate_required_amount(amount_per_portion: Decimal | None, portions: Decimal) -> Decimal | None:
    """Scale a known one-person amount, preserving unknown and fractional values.

    Raw recipe_ingredients.amount is for recipes.servings people. It must not be
    passed here as a one-person amount unless that basis has been established.
    This helper does not decide recipe normalization, rounding or purchase packs.
    """
    _validate_amount(portions)
    if amount_per_portion is None:
        return None
    _validate_amount(amount_per_portion)
    return amount_per_portion * portions


def calculate_stock_content(quantity: int, content_amount: Decimal | None) -> Decimal | None:
    """Multiply a count-managed stock's package count by its registered content.

    The result retains content_amount's unit. The caller must verify units and
    select the relevant stocks. This does not accept or estimate bulk remaining
    levels, parse product names or consume/update stock.
    """
    _validate_count(quantity)
    return calculate_required_amount(content_amount, Decimal(quantity))


def sum_amounts(amounts: Iterable[Decimal | None]) -> Decimal | None:
    """Sum quantities in one verified unit; any unknown makes the total unknown.

    Empty input means a confirmed empty set, not an unavailable inventory query.
    Known invalid values still raise even when another value is unknown.
    """
    total = Decimal("0")
    unknown = False
    for amount in amounts:
        if amount is None:
            unknown = True
        else:
            _validate_amount(amount)
            total += amount
    return None if unknown else total


def calculate_shortage(required: Decimal | None, available: Decimal | None) -> Decimal | None:
    """Return max(required - available, 0), or unknown if either input is unknown."""
    for amount in (required, available):
        if amount is not None:
            _validate_amount(amount)
    if required is None or available is None:
        return None
    return max(required - available, Decimal("0"))


def three_day_water_reference_ml(member_count: int) -> Decimal:
    """Real people (including infants) × 3000 ml/day × 3 days.

    This includes drinking and cooking. Recipe cooking water is a separate
    subtotal; it is not added to this reference. Meal portion factors are not
    accepted as a substitute for real people. Zero is an arithmetic boundary,
    not a decision to allow an empty family in the public API.
    """
    _validate_count(member_count)
    return Decimal(member_count) * Decimal("3000") * Decimal("3")
