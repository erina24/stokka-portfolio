"""Request-local scope/ID ledger plus read-only DB context, not allocation/quota.

One Backend worker for the current local Compose: a callback hitting a different
worker fails closed. Multi-worker deployment needs a shared expiring registry.
"""

from copy import deepcopy
from datetime import datetime
from functools import lru_cache
import hashlib
import os
from threading import Lock
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from core.errors import ApiException
from core.meal_context import ContextError, MealContext
from core.meal_deadline import MealDeadline, MealWorkCancelled, guard_meal_sql
from models import Category, AgeGroup, FamilyMember, Household, MemberDislike, StockItem, Subcategory, Unit
from schemas.recipe_search import RecipeSearchCriteria, RecipeSearchResult
from services.account_repository import SqlAccountRepository
from services.meal_alternatives import filter_family_candidates
from services.recipe_master_generation import read_recipe_master_generation
from services.recipe_search_cache import RecipeSearchCache, RecipeSearchCacheQuery
from services.recipe_search_service import RecipeSearchService


class MealRequestRegistry:
    def __init__(self):
        self._lock = Lock()
        self._requests = {}

    def open(self, context: MealContext, deadline: MealDeadline | None = None):
        with self._lock:
            self._requests[context.request_id] = {"context": context, "calls": 0, "recipes": set(),
                                                 "candidates": set(), "relations": set(), "failed": False,
                                                 "recipe_data": {}, "relation_tags": {},
                                                 "deadline": deadline or MealDeadline(240)}

    def close(self, context: MealContext):
        with self._lock:
            entry = self._requests.pop(context.request_id, None)
            if entry is not None:
                entry["deadline"].cancel()

    def snapshot(self, context: MealContext):
        with self._lock:
            entry = self._requests.get(context.request_id)
            if entry is None or entry["context"] != context:
                raise ContextError()
            entry["deadline"].check()
            return {k: (deepcopy(v) if isinstance(v, (set, dict)) else v) for k, v in entry.items()}

    def deadline(self, context: MealContext) -> MealDeadline:
        return self.snapshot(context)["deadline"]

    def record(self, context: MealContext, result: RecipeSearchResult | None):
        with self._lock:
            entry = self._requests.get(context.request_id)
            if entry is None or entry["context"] != context:
                raise ContextError()
            entry["deadline"].check()
            if result is None:
                entry["failed"] = True
                return
            entry["calls"] += 1
            for recipe in result.recipes:
                data = recipe.model_dump()
                previous = entry['recipe_data'].get(recipe.id)
                if previous is not None and previous != data:
                    entry['failed'] = True
                    raise ValueError('Recipe changed between Tool calls')
                entry['recipe_data'][recipe.id] = deepcopy(data)
            for relation in result.alternative_relations:
                pair = (relation.recipe_id, relation.alternative_recipe_id)
                if pair in entry['relation_tags'] and entry['relation_tags'][pair] != relation.dislike_tag_code:
                    entry['failed'] = True
                    raise ValueError('Recipe relation changed between Tool calls')
                entry['relation_tags'][pair] = relation.dislike_tag_code
            entry["recipes"].update(r.id for r in result.recipes)
            entry["candidates"].update(result.candidate_ids)
            entry["relations"].update((r.recipe_id, r.alternative_recipe_id) for r in result.alternative_relations)


registry = MealRequestRegistry()


def _cache_namespace(db: Session) -> str:
    environment = os.getenv("APP_ENV", "local").strip() or "local"
    database_identity = db.get_bind().url.render_as_string(hide_password=True)
    digest = hashlib.sha256(f"{environment}\0{database_identity}".encode("utf-8")).hexdigest()
    return f"rs-{digest[:48]}"


@lru_cache(maxsize=8)
def _recipe_search_cache_for_namespace(namespace: str) -> RecipeSearchCache:
    return RecipeSearchCache.from_env(namespace=namespace)


def _recipe_search_cache(db: Session) -> RecipeSearchCache:
    return _recipe_search_cache_for_namespace(_cache_namespace(db))


def _account(db: Session, uid: str):
    account = SqlAccountRepository(db).find_by_uid(uid)
    if account is None:
        raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
    return account


def _stocks(db: Session, household_id: int, *, today=None):
    today = today or datetime.now(ZoneInfo("Asia/Tokyo")).date()
    return db.execute(select(
        Subcategory.code, StockItem.quantity_type, StockItem.quantity, StockItem.remaining_level,
        StockItem.content_amount, StockItem.content_unit, StockItem.expires_on, StockItem.expiry_type,
        StockItem.id.label('stock_id'), StockItem.name.label('stock_name'), StockItem.version,
        StockItem.expiry_precision, StockItem.unit_id, Unit.code.label('unit_code'), Subcategory.stockpile_group_code,
        Category.code.label('category_major_code'),
    ).join(Subcategory, StockItem.subcategory_id == Subcategory.id)
      .join(Category, StockItem.category_id == Category.id).outerjoin(Unit, StockItem.unit_id == Unit.id).where(
        StockItem.household_id == household_id,
        or_(StockItem.quantity > 0, StockItem.remaining_level.in_(["full", "half", "low"])),
        # Only agreed best-before/use-by expiration exclusion. estimated ranking
        # and eligibility remain domain-validation work, not silently finalized.
        or_(StockItem.expiry_type.is_(None), StockItem.expiry_type.notin_(["best_before", "use_by"]),
            StockItem.expires_on >= today),
    ).order_by(StockItem.expires_on.asc().nulls_last(), StockItem.id)).all()


def prepare_input(db: Session, uid: str, *, kind: str, mode: str, deadline: MealDeadline | None = None,
                  capture: dict | None = None, as_of=None):
    deadline = deadline or MealDeadline(240)
    with guard_meal_sql(db, deadline):
        return _prepare_input(db, uid, kind=kind, mode=mode, capture=capture, as_of=as_of)


def _family_input(db: Session, household_id: int):
    members = []
    member_ids = {}
    for index, (member, portion) in enumerate(db.execute(select(FamilyMember, AgeGroup.portion)
            .join(AgeGroup, FamilyMember.age_group == AgeGroup.code)
            .where(FamilyMember.household_id == household_id)
            .order_by(FamilyMember.sort_order, FamilyMember.id)), 1):
        dislikes = db.scalars(select(MemberDislike).where(MemberDislike.family_member_id == member.id)
                             .order_by(MemberDislike.id)).all()
        members.append({"member_ref": f"m{index}", "age_group": member.age_group, "portion": str(portion),
                        "dislikes": [{"kind": d.kind, "name": d.name, "tag_code": d.tag_code,
                                      "group_code": d.group_code} for d in dislikes]})
        member_ids[f'm{index}'] = str(member.id)
    return members, member_ids


def _prepare_input(db: Session, uid: str, *, kind: str, mode: str, capture=None, as_of=None):
    account = _account(db, uid)
    household = db.get(Household, account.household_id)
    members, member_ids = _family_input(db, account.household_id)
    as_of = as_of or datetime.now(ZoneInfo('Asia/Tokyo')).date()
    stock_rows = _stocks(db, account.household_id, today=as_of)
    stocks = [{"category_minor_code": r.code, "quantity_type": r.quantity_type, "quantity": r.quantity,
               "remaining_level": r.remaining_level,
               "content_amount": str(r.content_amount) if r.content_amount is not None else None,
               "content_unit": r.content_unit, "expires_on": r.expires_on.isoformat() if r.expires_on else None,
               "expiry_type": r.expiry_type} for r in stock_rows]
    if capture is not None:
        # This private snapshot is never included in the model payload.
        capture.update(member_ids=member_ids, stocks=[dict(row._mapping) for row in stock_rows], as_of=as_of)
    return account, {"kind": kind, "mode": mode, "members": members, "stocks": stocks,
                     "cooking_time_minutes": household.cooking_time_minutes}


def scoped_search(db: Session, context: MealContext, deadline: MealDeadline | None = None) -> RecipeSearchResult:
    registry.snapshot(context)
    deadline = deadline or registry.deadline(context).child(10)
    try:
        with guard_meal_sql(db, deadline):
            account = _account(db, context.uid)
            if account.household_id != context.household_id:
                raise ContextError()
            codes = list(dict.fromkeys(row.code for row in _stocks(db, context.household_id)))
            household = db.get(Household, context.household_id)
            criteria = RecipeSearchCriteria(
                stock_subcategory_codes=codes, mode=context.mode,
                cooking_time_minutes=household.cooking_time_minutes,
            )
            generation = read_recipe_master_generation(db)
            if generation is None:
                result = RecipeSearchService(db).search(criteria)
            else:
                query = RecipeSearchCacheQuery(
                    household_id=context.household_id,
                    master_generation=generation,
                    stock_subcategory_codes=codes,
                    mode=context.mode,
                    cooking_time_minutes=household.cooking_time_minutes,
                )
                result = _recipe_search_cache(db).get_or_load(
                    query, lambda: RecipeSearchService(db).search(criteria), deadline=deadline
                )
            members, _ = _family_input(db, account.household_id)
            result = filter_family_candidates(result, {'members': members, 'mode': context.mode,
                'cooking_time_minutes': household.cooking_time_minutes})
            deadline.check()
            registry.record(context, result)
            return result
    except Exception:
        try:
            registry.record(context, None)
        except (ContextError, MealWorkCancelled, TimeoutError):
            pass  # A finished/cancelled request must not be reopened for diagnostics.
        raise
