"""Issue #84: read master rules and calculate, without selecting household stock.

Sources: Issue #84 (11/29 rounding agreement), DB design v0.4 §§4-7,
4-10c/e, 4-18. Stocks must already be selected and measured in a verified unit.
No one-package/one-meal assumption, expiry filter, bulk conversion, access policy,
public JSON contract or persistence is introduced here. Master values are data,
not confirmation of the provisional stockpile reference itself.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Context, Decimal, DecimalException, Inexact, ROUND_CEILING, ROUND_FLOOR, localcontext

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import AgeGroup, StockpileGroup, Subcategory
from services.meal_calculations import (
    calculate_required_amount,
    calculate_shortage,
    sum_amounts,
    total_portions,
)


@dataclass(frozen=True)
class StockAmount:
    """One caller-selected stock measurement, not a raw package count.

    amount=None requires a reason (e.g. no_content_amount, bulk_remaining or
    conversion_pending). Known zero covers confirmed quantity=0 / bulk=empty.
    The caller must NOT convert food packages to meals without an agreed basis.
    """

    subcategory_code: str
    amount: Decimal | None
    amount_unit: str | None
    unknown_reason: str | None = None


@dataclass(frozen=True)
class StockpileCalculation:
    stockpile_group_code: str
    name: str
    amount_unit: str
    required_amount: int
    stock_amount: int | None
    shortage_amount: int | None
    # Ordered unique reasons; stored as the DB array and returned as a JSON array.
    stock_unknown_reasons: tuple[str, ...] | None


@dataclass(frozen=True)
class ShoppingListCalculation:
    days: int
    member_count: int
    total_portion: Decimal
    items: tuple[StockpileCalculation, ...]


def _code(value: str) -> None:
    if not isinstance(value, str):
        raise TypeError("Codes must be strings")
    if not value or not value.strip():
        raise ValueError("Codes must not be blank")


def _integer_amount(value: Decimal, rounding: str) -> int:
    rounded = value.to_integral_value(rounding=rounding)
    # shopping_list_items uses signed PostgreSQL bigint, not integer.
    if not 0 <= rounded <= Decimal("9223372036854775807"):
        raise ValueError("Calculated amount is outside DB bigint bounds")
    return int(rounded)


def _validate_stock(stock: StockAmount) -> None:
    if not isinstance(stock, StockAmount):
        raise TypeError("Stocks must be StockAmount measurements")
    _code(stock.subcategory_code)
    if stock.amount_unit is not None:
        _code(stock.amount_unit)
    if stock.amount is None:
        if not isinstance(stock.unknown_reason, str):
            raise TypeError("Unknown amounts require a string reason")
        if not stock.unknown_reason.strip() or len(stock.unknown_reason) > 50:
            raise ValueError("Unknown reasons must be nonblank and fit the DB reason column")
    else:
        sum_amounts([stock.amount])  # Reuse #76's Decimal/type/nonnegative validation.
        if stock.amount_unit is None or stock.unknown_reason is not None:
            raise ValueError("Known amounts need a unit and no unknown reason")


class ShoppingListCalculationService:
    """Read shared masters using the caller's Session; never query household data.

    Caller owns authorization, stock selection/conversion and transaction scope.
    No commit/rollback, automatic flush, cache or error-to-empty fallback. Multiple
    master reads do not promise a transaction-wide consistent snapshot by default.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def calculate(
        self, *, member_age_codes: Iterable[str], days: int, stocks: Iterable[StockAmount]
    ) -> ShoppingListCalculation:
        if not isinstance(days, int) or isinstance(days, bool):
            raise TypeError("Days must be an integer")
        if days not in (3, 7):
            raise ValueError("Days must fit the DB contract (3 or 7); access policy is separate")
        if isinstance(member_age_codes, (str, bytes)) or isinstance(stocks, (str, bytes)):
            raise TypeError("Members and stocks must be iterables of individual values")
        members, measurements = tuple(member_age_codes), tuple(stocks)
        # Match #76's precision premise without inheriting a reduced caller context.
        # Within 28 significant digits no intermediate rounding is permitted here;
        # an inexact aggregate fails instead of understating a rounded shortage.
        context = Context(prec=28)
        context.traps[Inexact] = True
        try:
            with localcontext(context):
                return self._calculate(members, days, measurements)
        except DecimalException:
            raise ValueError("Calculation exceeds the supported Decimal precision/range") from None

    def _calculate(
        self, members: tuple[str, ...], days: int, stocks: tuple[StockAmount, ...]
    ) -> ShoppingListCalculation:
        with self.db.no_autoflush:
            # Column rows bypass ORM identity-map caches without overwriting pending edits.
            groups = list(self.db.execute(
                select(StockpileGroup.code, StockpileGroup.name, StockpileGroup.daily_amount,
                       StockpileGroup.amount_unit, StockpileGroup.uses_age_portion)
                .order_by(StockpileGroup.sort_order, StockpileGroup.code)
            ))
            ages = {code: portion for code, portion in self.db.execute(select(AgeGroup.code, AgeGroup.portion))}
            mappings = {code: group for code, group in self.db.execute(
                select(Subcategory.code, Subcategory.stockpile_group_code)
            )}
        if not groups or not ages:
            raise ValueError("Required calculation masters are unavailable")
        for age_code, portion in ages.items():
            _code(age_code)
            total_portions([portion])
        for code in members:
            _code(code)
            if code not in ages:
                raise ValueError("Member age code is not registered in the master")
        portions = total_portions(ages[code] for code in members)
        amounts: dict[str, list[Decimal | None]] = {}
        reasons: dict[str, list[str]] = {}
        for group in groups:
            _code(group.code)
            if group.code in amounts:
                raise ValueError("Duplicate stockpile group")
            if group.amount_unit not in ("ml", "meal", "times"):
                raise ValueError("Invalid master amount unit")
            if not isinstance(group.uses_age_portion, bool):
                raise TypeError("Master uses_age_portion must be boolean")
            daily_amount = sum_amounts([group.daily_amount])
            if daily_amount is None or daily_amount <= 0:
                raise ValueError("Master daily amount must be positive")
            amounts[group.code], reasons[group.code] = [], []
        group_by_code = {group.code: group for group in groups}
        for mapped_group in mappings.values():
            if mapped_group is not None and mapped_group not in group_by_code:
                raise ValueError("Subcategory refers to an unavailable stockpile group")
        for stock in stocks:
            _validate_stock(stock)
            if stock.subcategory_code not in mappings:
                raise ValueError("Stock subcategory is not registered; no category fallback")
            code = mappings[stock.subcategory_code]
            if code is None:
                continue  # Explicitly excluded by the DB master, not a hard-coded category list.
            amount, reason = stock.amount, stock.unknown_reason
            if amount is not None and stock.amount_unit != group_by_code[code].amount_unit:
                amount, reason = None, "unit_mismatch"
            amounts[code].append(amount)
            if reason is not None and reason not in reasons[code]:
                reasons[code].append(reason)
        items = []
        for group in groups:
            basis = portions if group.uses_age_portion else Decimal(len(members))
            required = calculate_required_amount(group.daily_amount, basis)
            required = calculate_required_amount(required, Decimal(days))
            required_integer = _integer_amount(required, ROUND_CEILING)
            available = sum_amounts(amounts[group.code])
            available_integer = None if available is None else _integer_amount(available, ROUND_FLOOR)
            shortage = calculate_shortage(Decimal(required_integer),
                                          None if available_integer is None else Decimal(available_integer))
            items.append(StockpileCalculation(
                stockpile_group_code=group.code, name=group.name, amount_unit=group.amount_unit,
                required_amount=required_integer, stock_amount=available_integer,
                shortage_amount=None if shortage is None else int(shortage),
                stock_unknown_reasons=tuple(reasons[group.code]) or None,
            ))
        return ShoppingListCalculation(days, len(members), portions, tuple(items))
