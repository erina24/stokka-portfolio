"""Household shopping calculations/storage and the §7-9 public application boundary.

Use the common entitlement; no AI/quota calls. Each operation owns its Session.
Empty-family/no-saved GET returns 409. Public aggregates must fit JS safe
integers; the final overflow HTTP contract is pending. Until agreed, the safe
common 500 boundary rejects invalid output without committing a replacement.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo
from decimal import Context, Decimal, DecimalException, Inexact, localcontext
from typing import Literal

from sqlalchemy import delete, func, select

from core.auth import CurrentUser
from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from models import (AgeGroup, FamilyMember, Household, ShoppingList, ShoppingListItem, ShoppingListUnclassifiedStock,
                    StockItem, StockpileGroup, StorageLocation, Subcategory, Unit, User)
from services.entitlement_service import get_entitlement
from services.meal_calculations import calculate_stock_content, total_portions
from schemas.shopping_lists import ShoppingListResponse
from services.shopping_list_calculations import (ShoppingListCalculation, ShoppingListCalculationService,
                                                StockAmount, StockpileCalculation)


class ShoppingListPreparationPending(ValueError):
    """An internal preparation step is unresolved; never substitute a default."""


@dataclass(frozen=True)
class ShoppingStock:
    id: str
    subcategory_code: str | None
    stockpile_group_code: str | None
    amount_unit: str | None
    quantity_type: str
    quantity: int | None
    remaining_level: str | None
    unit_code: str | None
    content_amount: Decimal | None
    content_unit: str | None
    expires_on: date | None
    storage_location_code: str | None


@dataclass(frozen=True)
class ShoppingListInputs:
    household_id: int
    member_age_codes: tuple[str, ...]
    stocks: tuple[ShoppingStock, ...]


@dataclass(frozen=True)
class UnclassifiedStock:
    stock_id: str
    stock_name: str


@dataclass(frozen=True)
class SavedShoppingList:
    id: str
    calculated_at: datetime
    calculation: ShoppingListCalculation
    unclassified_stocks: tuple[UnclassifiedStock, ...] = ()


@dataclass(frozen=True)
class PreparedShoppingStock:
    """Internal per-stock diagnostic, not a persisted/public reason schema."""

    stock_id: str
    status: Literal["known", "zero", "unknown", "classification_unknown", "excluded"]
    reason: str | None
    measurement: StockAmount | None


@dataclass(frozen=True)
class PreparedShoppingList:
    stocks: tuple[PreparedShoppingStock, ...]
    # Classifiable stock is calculated; unknown classification is returned separately.
    calculation: ShoppingListCalculation


def confirmed_zero_amount(stock: ShoppingStock) -> StockAmount:
    """Normalize only agreed zero/empty amounts in their DB group's unit.

    This does not decide whether a stock belongs in the aggregate. Unknown
    classification/unit and every positive remaining amount are explicit blockers.
    """
    if not isinstance(stock, ShoppingStock):
        raise TypeError("Expected an internal stock snapshot")
    empty = ((stock.quantity_type == "count" and type(stock.quantity) is int and stock.quantity == 0)
             or (stock.quantity_type == "bulk" and stock.remaining_level == "empty"))
    if not empty or not stock.subcategory_code or not stock.stockpile_group_code or stock.amount_unit is None:
        raise ShoppingListPreparationPending("Stock selection or conversion is unresolved")
    return StockAmount(stock.subcategory_code, Decimal("0"), stock.amount_unit)


def _reference_date(as_of: date) -> None:
    if type(as_of) is not date:
        raise TypeError("Pass the backend's explicit reference date, not a datetime or inferred timezone")


def _raw_stock(stock: ShoppingStock) -> None:
    """Reject malformed snapshots rather than disguising data errors as unknown."""
    if not isinstance(stock, ShoppingStock):
        raise TypeError("Expected an internal stock snapshot")
    if not isinstance(stock.id, str) or not stock.id.isascii() or not stock.id.isdecimal():
        raise ValueError("Stock ID must be an ASCII digit string")
    if len(stock.id) > 19 or not 0 < int(stock.id) <= 9223372036854775807:
        raise ValueError("Stock ID must fit positive bigint")
    if stock.quantity_type == "count":
        if type(stock.quantity) is not int or not 0 <= stock.quantity <= 999:
            raise ValueError("Count must be an integer within the stock DB range")
        if stock.remaining_level is not None or not isinstance(stock.unit_code, str) or not stock.unit_code.strip():
            raise ValueError("Count requires a registered unit and no bulk remaining level")
        empty = stock.quantity == 0
    elif stock.quantity_type == "bulk":
        if stock.quantity is not None or stock.unit_code is not None or stock.remaining_level not in (
            "full", "half", "low", "empty",
        ):
            raise ValueError("Invalid bulk snapshot")
        empty = stock.remaining_level == "empty"
    else:
        raise ValueError("Invalid quantity type")
    if stock.expires_on is not None and type(stock.expires_on) is not date:
        raise TypeError("Expiry must be a date or None")
    if stock.expires_on is None and not empty:
        raise ValueError("Nonempty stock requires an expiry under the existing DB constraint")
    if stock.content_amount is None:
        if stock.content_unit is not None:
            raise ValueError("Content amount and unit must be present together")
    else:
        amount = stock.content_amount
        if not isinstance(amount, Decimal) or not amount.is_finite() or not 0 < amount <= Decimal("999999.99"):
            raise ValueError("Content amount must fit the registered positive Decimal range")
        numerator, denominator = amount.as_integer_ratio()
        if numerator * 100 % denominator or stock.content_unit not in ("g", "ml"):
            raise ValueError("Content amount/unit must match the existing DB contract without rounding")
    for code in (stock.subcategory_code, stock.stockpile_group_code):
        if code is not None and (not isinstance(code, str) or not code.strip()):
            raise ValueError("Classification codes must be nonblank or None")
    if stock.subcategory_code is None and stock.stockpile_group_code is not None:
        raise ValueError("A stockpile group cannot replace an unknown subcategory")
    if stock.stockpile_group_code is None:
        if stock.amount_unit is not None:
            raise ValueError("Excluded/unknown groups cannot claim a measurement unit")
    elif stock.amount_unit not in ("ml", "meal", "times"):
        raise ValueError("Invalid or missing group measurement unit")


def prepare_shopping_stocks(stocks, *, as_of: date) -> tuple[PreparedShoppingStock, ...]:
    """12/2 approval: one count=one meal/time; registered ml for water.

    Group mappings/units come from DB snapshots, not food/location enums. Expiry
    day remains usable. Nonempty bulk levels never imply a fractional ratio.
    Multiple reasons are retained in the calculation and persisted as an array.
    """
    _reference_date(as_of)
    if isinstance(stocks, (str, bytes, dict)):
        raise TypeError("Stocks must be individual internal snapshots")
    context = Context(prec=28)
    context.traps[Inexact] = True
    prepared, seen = [], set()
    try:
        with localcontext(context):
            for stock in stocks:
                _raw_stock(stock)
                # IDs are DB bigint identities, even when their input strings
                # use different leading-zero representations. Keep the original
                # diagnostic ID but never count the same numeric identity twice.
                numeric_id = int(stock.id)
                if numeric_id in seen:
                    raise ValueError("Duplicate stock IDs cannot be aggregated twice")
                seen.add(numeric_id)
                measurement = None
                if stock.expires_on is not None and stock.expires_on < as_of:
                    status, reason = "excluded", "expired"
                elif stock.subcategory_code is None:
                    status, reason = "classification_unknown", "missing_subcategory"
                elif stock.stockpile_group_code is None:
                    status, reason = "excluded", "group_not_targeted"
                elif stock.quantity == 0 or stock.remaining_level == "empty":
                    status, reason = "zero", None
                    measurement = confirmed_zero_amount(stock)
                else:
                    if stock.quantity_type == "bulk":
                        amount, reason = None, "bulk_remaining"
                    elif stock.amount_unit in ("meal", "times"):
                        amount, reason = Decimal(stock.quantity), None
                    elif stock.content_amount is None:
                        amount, reason = None, "no_content_amount"
                    elif stock.content_unit != "ml":
                        amount, reason = None, "unit_mismatch"
                    else:
                        amount = calculate_stock_content(stock.quantity, stock.content_amount)
                        reason = None
                    status = "unknown" if amount is None else "known"
                    measurement = StockAmount(stock.subcategory_code, amount, stock.amount_unit, reason)
                prepared.append(PreparedShoppingStock(stock.id, status, reason, measurement))
    except DecimalException:
        raise ValueError("Stock conversion exceeds the supported Decimal precision/range") from None
    return tuple(prepared)


def _uid(user: CurrentUser) -> str:
    if not isinstance(user, CurrentUser):
        raise TypeError("A server-authenticated CurrentUser is required")
    if not isinstance(user.uid, str) or not user.uid.strip():
        raise ValueError("Authenticated UID must not be blank")
    return user.uid


def _days(days: int) -> None:
    if type(days) is not int:
        raise TypeError("Days must be an integer")
    if days not in (3, 7):
        raise ValueError("Unsupported storage days; availability policy is separate")


def _amount(value: int) -> None:
    if type(value) is not int or not 0 <= value <= 9223372036854775807:
        raise ValueError("Stored amounts must fit nonnegative bigint")


class ShoppingListService:
    def __init__(self, session_factory=None):
        self._session_factory = session_factory

    def _session(self):
        if self._session_factory is None:
            from database import SessionLocal
            return SessionLocal()
        return self._session_factory()

    @staticmethod
    def _household(db, uid, *, write=False):
        # Lock the current membership before the household, in the same order for
        # reads and writes. Do not trust a supplied household/list ID or cached ORM.
        household_id = db.scalar(select(User.household_id).where(User.firebase_uid == uid)
                                 .with_for_update(read=not write))
        if household_id is None:
            raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
        # Serialize shopping writers but allow household KEY SHARE from cook-log
        # FK checks while that transaction holds stock rows needed by our reader.
        exists = db.scalar(select(Household.id).where(Household.id == household_id)
                           .with_for_update(read=not write, key_share=write))
        if exists is None:
            raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
        return household_id

    def load_inputs(self, user: CurrentUser) -> ShoppingListInputs:
        uid = _uid(user)
        with self._session() as db, db.begin():
            household_id = self._household(db, uid)
            return self._load_inputs(db, household_id)

    @staticmethod
    def _load_inputs(db, household_id, *, lock=False) -> ShoppingListInputs:
        ages = tuple(db.scalars(select(FamilyMember.age_group)
                               .where(FamilyMember.household_id == household_id)
                               .order_by(FamilyMember.sort_order, FamilyMember.id)))
        query = (select(StockItem, Subcategory.code, StockpileGroup.code,
                                 StockpileGroup.amount_unit, Unit.code, StorageLocation.code)
                          .outerjoin(Subcategory, StockItem.subcategory_id == Subcategory.id)
                          .outerjoin(StockpileGroup, Subcategory.stockpile_group_code == StockpileGroup.code)
                          .outerjoin(Unit, StockItem.unit_id == Unit.id)
                          .outerjoin(StorageLocation, StockItem.storage_location_id == StorageLocation.id)
                          .where(StockItem.household_id == household_id).order_by(StockItem.id))
        if lock:
            query = query.with_for_update(read=True, of=StockItem)
        rows = db.execute(query)
        stocks = tuple(ShoppingStock(str(item.id), minor, group, amount_unit, item.quantity_type,
                                     item.quantity, item.remaining_level, unit, item.content_amount,
                                     item.content_unit, item.expires_on, location)
                       for item, minor, group, amount_unit, unit, location in rows)
        return ShoppingListInputs(household_id, ages, stocks)

    def calculate_from_inventory(self, user: CurrentUser, days: int, *, as_of: date) -> PreparedShoppingList:
        """Read/prepare/calculate without saving or claiming paid authorization.

        Unclassified stock is diagnosed separately; classified stock is calculated.
        Multiple unknown reasons are kept intact for array persistence.
        Household locks follow existing reads, not a cross-API snapshot guarantee.
        """
        uid = _uid(user)
        _days(days)
        _reference_date(as_of)
        with self._session() as db, db.begin():
            household_id = self._household(db, uid)
            inputs = self._load_inputs(db, household_id)
            prepared = prepare_shopping_stocks(inputs.stocks, as_of=as_of)
            result = ShoppingListCalculationService(db).calculate(
                member_age_codes=inputs.member_age_codes, days=days,
                stocks=tuple(stock.measurement for stock in prepared if stock.measurement is not None),
            )
            return PreparedShoppingList(prepared, result)

    @staticmethod
    def _validate_calculation(db, result):
        if not isinstance(result, ShoppingListCalculation):
            raise TypeError("An internal calculation result is required")
        _days(result.days)
        if type(result.member_count) is not int or not 0 <= result.member_count <= 32767:
            raise ValueError("Member count must fit nonnegative smallint")
        portion = result.total_portion
        if not isinstance(portion, Decimal) or not portion.is_finite() or not Decimal("0") <= portion <= Decimal("999.9"):
            raise ValueError("Total portion must fit numeric(4,1)")
        numerator, denominator = portion.as_integer_ratio()
        if numerator * 10 % denominator:
            raise ValueError("Do not round portion when storing")
        if not isinstance(result.items, tuple):
            raise TypeError("Calculation items must be a tuple")
        groups = dict(db.execute(select(StockpileGroup.code, StockpileGroup.amount_unit)).all())
        seen = set()
        for item in result.items:
            if not isinstance(item, StockpileCalculation):
                raise TypeError("Invalid calculation item")
            if item.stockpile_group_code not in groups or item.stockpile_group_code in seen:
                raise ValueError("Unregistered or duplicate stockpile group")
            seen.add(item.stockpile_group_code)
            if item.amount_unit != groups[item.stockpile_group_code]:
                raise ShoppingListPreparationPending("Group unit changed; recalculate before saving")
            _amount(item.required_amount)
            if item.stock_amount is None:
                reasons = item.stock_unknown_reasons
                if not isinstance(reasons, tuple) or not reasons:
                    raise ValueError("Unknown stock requires at least one reason")
                if any(not isinstance(reason, str) or not reason.strip() or len(reason) > 50 for reason in reasons):
                    raise ValueError("Unknown reasons must be nonblank and fit the DB column")
                if len(set(reasons)) != len(reasons):
                    raise ValueError("Unknown reasons must be unique")
                if item.shortage_amount is not None:
                    raise ValueError("Unknown stock requires unknown shortage")
            else:
                _amount(item.stock_amount)
                _amount(item.shortage_amount)
                if item.stock_unknown_reasons is not None:
                    raise ValueError("Known stock cannot retain an unknown reason")
                if item.shortage_amount != max(item.required_amount - item.stock_amount, 0):
                    raise ValueError("Shortage is inconsistent with the calculated amounts")
        if not groups or seen != set(groups):
            raise ValueError("A complete group calculation is required")

    @staticmethod
    def _check_family(db, household_id, result):
        portions = list(db.scalars(select(AgeGroup.portion).join(FamilyMember, FamilyMember.age_group == AgeGroup.code)
                                   .where(FamilyMember.household_id == household_id)))
        context = Context(prec=28)
        context.traps[Inexact] = True
        with localcontext(context):
            current = total_portions(portions)
        if result.member_count != len(portions) or result.total_portion != current:
            raise ShoppingListPreparationPending("Family changed or calculation does not match this household")

    def save_calculation(self, user: CurrentUser, result: ShoppingListCalculation, *,
                         unclassified_stock_ids: tuple[str, ...] = ()) -> SavedShoppingList:
        uid = _uid(user)
        with self._session() as db, db.begin():
            household_id = self._household(db, uid, write=True)
            return self._save_calculation(db, household_id, result, unclassified_stock_ids)

    def _save_calculation(self, db, household_id, result, unclassified_stock_ids):
        self._validate_calculation(db, result)
        self._check_family(db, household_id, result)
        if not isinstance(unclassified_stock_ids, tuple):
            raise TypeError("Unclassified stock IDs must be a tuple")
        ids = []
        for stock_id in unclassified_stock_ids:
            if (not isinstance(stock_id, str) or not stock_id.isascii() or not stock_id.isdecimal()
                    or len(stock_id) > 19 or not 0 < int(stock_id) <= 9223372036854775807):
                raise ValueError("Invalid unclassified stock ID")
            ids.append(int(stock_id))
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate unclassified stock IDs")
        if ids:
            # Lock/check before persisting references; a foreign ID never becomes a visible name.
            found = set(db.scalars(select(StockItem.id).where(
                StockItem.id.in_(ids), StockItem.household_id == household_id,
                StockItem.subcategory_id.is_(None)).order_by(StockItem.id).with_for_update(read=True)))
            if found != set(ids):
                raise ValueError("Unclassified stock must belong to the authenticated household")
        parent = db.scalar(select(ShoppingList).where(ShoppingList.household_id == household_id,
                                                      ShoppingList.days == result.days))
        calculated_at = db.scalar(select(func.clock_timestamp()))
        if parent is None:
            parent = ShoppingList(household_id=household_id, days=result.days)
            db.add(parent)
        parent.member_count, parent.total_portion = result.member_count, result.total_portion
        parent.calculated_at = calculated_at
        db.flush()
        db.execute(delete(ShoppingListItem).where(ShoppingListItem.shopping_list_id == parent.id))
        db.execute(delete(ShoppingListUnclassifiedStock).where(
            ShoppingListUnclassifiedStock.shopping_list_id == parent.id))
        db.add_all([ShoppingListItem(
            shopping_list_id=parent.id, stockpile_group_code=item.stockpile_group_code,
            amount_unit=item.amount_unit, required_amount=item.required_amount,
            stock_amount=item.stock_amount, shortage_amount=item.shortage_amount,
            stock_unknown_reasons=list(item.stock_unknown_reasons or ()),
        ) for item in result.items])
        db.add_all([ShoppingListUnclassifiedStock(shopping_list_id=parent.id, stock_item_id=stock_id)
                    for stock_id in ids])
        db.flush()
        saved = self._read_saved(db, household_id, result.days)
        if saved is None:
            raise RuntimeError("Saved shopping list unavailable")
        return saved

    def get_saved(self, user: CurrentUser, days: int) -> SavedShoppingList | None:
        uid = _uid(user)
        _days(days)
        with self._session() as db, db.begin():
            # SHARE locks keep parent+items consistent with writes by this service.
            household_id = self._household(db, uid)
            return self._read_saved(db, household_id, days)

    @staticmethod
    def _read_saved(db, household_id, days):
        parent = db.scalar(select(ShoppingList).where(ShoppingList.household_id == household_id,
                                                      ShoppingList.days == days))
        if parent is None:
            return None
        rows = db.execute(select(ShoppingListItem, StockpileGroup.name)
                          .join(StockpileGroup, ShoppingListItem.stockpile_group_code == StockpileGroup.code)
                          .where(ShoppingListItem.shopping_list_id == parent.id)
                          .order_by(StockpileGroup.sort_order, StockpileGroup.code))
        items = tuple(StockpileCalculation(
            item.stockpile_group_code, name, item.amount_unit, item.required_amount,
            item.stock_amount, item.shortage_amount,
            tuple(item.stock_unknown_reasons) or None,
        ) for item, name in rows)
        result = ShoppingListCalculation(parent.days, parent.member_count, parent.total_portion, items)
        references = db.execute(select(StockItem.id, StockItem.name, StockItem.household_id)
            .select_from(ShoppingListUnclassifiedStock)
            .join(StockItem, ShoppingListUnclassifiedStock.stock_item_id == StockItem.id)
            .where(ShoppingListUnclassifiedStock.shopping_list_id == parent.id)
            .order_by(StockItem.id)).all()
        if any(owner != household_id for _, _, owner in references):
            raise ValueError("Stored classification references another household")
        unclassified = tuple(UnclassifiedStock(str(stock_id), name) for stock_id, name, _ in references)
        return SavedShoppingList(str(parent.id), parent.calculated_at, result, unclassified)

    @contextmanager
    def _public_transaction(self):
        # Includes rollback and Session.__exit__; raw DB exception text must not reach Uvicorn.
        try:
            with self._session() as db, db.begin():
                yield db
        except ApiException:
            raise
        except Exception:
            raise ApiException(500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE) from None

    @staticmethod
    def _response(saved: SavedShoppingList | None, days: int, can_recalculate: bool, *,
                  member_count: int | None = None, total_portion: Decimal | None = None) -> ShoppingListResponse:
        if saved is None:
            return ShoppingListResponse(status="not_created", shopping_list_id=None, days=days,
                member_count=member_count, total_portion=total_portion, calculated_at=None,
                can_recalculate=can_recalculate, items=[], unclassified_stocks=[])
        calculation = saved.calculation
        # The public response schema enforces the agreed JS-safe integer range.
        # Validate before commit; never round or coerce overflow to a string.
        return ShoppingListResponse(status="saved", shopping_list_id=saved.id, days=days,
            member_count=calculation.member_count, total_portion=calculation.total_portion,
            calculated_at=saved.calculated_at, can_recalculate=can_recalculate,
            items=[dict(stockpile_group_code=item.stockpile_group_code, stockpile_group_name=item.name,
                        amount_unit=item.amount_unit, required_amount=item.required_amount,
                        stock_amount=item.stock_amount, shortage_amount=item.shortage_amount,
                        stock_unknown_reasons=list(item.stock_unknown_reasons or ())) for item in calculation.items],
            unclassified_stocks=[dict(stock_id=item.stock_id, stock_name=item.stock_name)
                                 for item in saved.unclassified_stocks])

    def get_response(self, user: CurrentUser, days: int) -> ShoppingListResponse:
        uid = _uid(user)
        _days(days)
        with self._public_transaction() as db:
            household_id = self._household(db, uid)
            allowed = get_entitlement(db, household_id).paid_features_enabled
            saved = self._read_saved(db, household_id, days)
            if saved is not None:
                return self._response(saved, days, allowed)
            # Need current family only for not_created; never recalculate inventory on GET.
            ages = tuple(db.scalars(select(FamilyMember.age_group).where(
                FamilyMember.household_id == household_id).order_by(FamilyMember.id)))
            if not ages:
                raise ApiException(409, "FAMILY_NOT_CONFIGURED", "家族の人数を登録してください")
            portions = dict(db.execute(select(AgeGroup.code, AgeGroup.portion)).all())
            with localcontext(Context(prec=28)):
                portion = total_portions(portions[age] for age in ages)
            return self._response(None, days, allowed, member_count=len(ages), total_portion=portion)

    def recalculate(self, user: CurrentUser, days: int) -> ShoppingListResponse:
        uid = _uid(user)
        _days(days)
        with self._public_transaction() as db:
            # One household write lock covers authorization, input reads, calculation and save.
            household_id = self._household(db, uid, write=True)
            allowed = get_entitlement(db, household_id).paid_features_enabled
            if not allowed:
                raise ApiException(403, "PAID_FEATURE_REQUIRED", "この機能は、お試し期間中か、有料プランで使えます")
            inputs = self._load_inputs(db, household_id, lock=True)
            if not inputs.member_age_codes:
                raise ApiException(409, "FAMILY_NOT_CONFIGURED", "家族の人数を登録してください")
            # DB permits null expiry only for count=0 / bulk=empty. The shared
            # preparation validates that invariant and uses known zero only when
            # classification is available; unclassified stock remains separate.
            prepared = prepare_shopping_stocks(inputs.stocks, as_of=datetime.now(UTC).astimezone(ZoneInfo("Asia/Tokyo")).date())
            result = ShoppingListCalculationService(db).calculate(member_age_codes=inputs.member_age_codes,
                days=days, stocks=tuple(stock.measurement for stock in prepared if stock.measurement is not None))
            unclassified = tuple(stock.stock_id for stock in prepared if stock.status == "classification_unknown")
            saved = self._save_calculation(db, household_id, result, unclassified)
            # Validate/serialize the complete response before commit so failed projection preserves old data.
            response = self._response(saved, days, allowed)
            response.model_dump(mode="json")
            return response
