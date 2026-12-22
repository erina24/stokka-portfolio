from decimal import Decimal, ROUND_CEILING

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Unit


_MEAL_LABELS = {'breakfast': '朝食', 'lunch': '昼食', 'dinner': '夕食'}
_MEASUREMENT_SYMBOLS = frozenset({'g', 'ml'})


class MissingUnitMasterError(RuntimeError):
    def __init__(self, unit_codes: set[str]):
        self.unit_codes = frozenset(unit_codes)
        super().__init__('Registered unit master entries are missing')


def meal_display_name(meal_code: str) -> str:
    try:
        return _MEAL_LABELS[meal_code]
    except KeyError as error:
        raise ValueError('Unsupported meal code') from error


def format_decimal(value: Decimal) -> str:
    number = format(value, 'f')
    if '.' in number:
        number = number.rstrip('0').rstrip('.')
    return number


def format_quantity(value: Decimal, unit_name: str) -> str:
    return format_decimal(value) + unit_name


def format_shortage_quantity(value: Decimal, unit_code: str | None,
                             unit_names: dict[str, str]) -> str:
    unit_name = unit_display_name(unit_code, unit_names)
    if unit_code is not None and unit_code not in _MEASUREMENT_SYMBOLS:
        value = value.to_integral_value(rounding=ROUND_CEILING)
    return format_quantity(value, unit_name)


def load_unit_names(db: Session, unit_codes: set[str]) -> dict[str, str]:
    codes = set(unit_codes)
    if not codes:
        return {}
    registered_codes = codes - _MEASUREMENT_SYMBOLS
    names = (dict(db.execute(select(Unit.code, Unit.name).where(Unit.code.in_(registered_codes))).all())
             if registered_codes else {})
    missing = registered_codes - names.keys()
    if missing:
        raise MissingUnitMasterError(missing)
    return names | {code: code for code in codes & _MEASUREMENT_SYMBOLS}


def unit_display_name(unit_code: str | None, unit_names: dict[str, str]) -> str:
    if unit_code is None:
        return ''
    try:
        return unit_names[unit_code]
    except KeyError as error:
        raise ValueError('Unit display name was not loaded') from error
