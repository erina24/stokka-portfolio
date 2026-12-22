"""Household-scoped proposal persistence, independent of Agent/public API.

Construct with a household ID resolved by the backend's authenticated account
lookup, never an AI/browser household claim. Reads always join that household.
save() uses one SAVEPOINT and flushes, but does not commit the caller transaction.
Replacement expires retained cooked history without adding a fixed lifetime.
Family-change invalidation must be connected by the family update owner.
"""

from datetime import datetime, timezone
import json

from pydantic import TypeAdapter
from sqlalchemy import delete, or_, select, update, null
from sqlalchemy.orm import Session, selectinload

from models import (CookLog, FamilyMember, Household, MealPlan, MealPlanAlternative, MealPlanAlternativeMember,
                    MealPlanItem, MealPlanStockUse, MealPlanUnfilledSlot, StockItem)
from schemas.meal_proposals import (CalculationSnapshotV2, StoredCalculationSnapshot, MealProposalToSave, MealUnfilledSlot, SavedMealAlternative,
                                    SavedMealProposal, SavedMealSuggestion, SavedStockUse)
from schemas.recipe_search import RecipeId
from services.meal_audience import age_group_counts


_ID = TypeAdapter(RecipeId)
_SNAPSHOT = TypeAdapter(StoredCalculationSnapshot)
_MEAL_ORDER = {meal: order for order, meal in enumerate(("breakfast", "lunch", "dinner"))}


class MealProposalStore:
    def __init__(self, db: Session, household_id: int):
        if type(household_id) is not int:
            raise TypeError("household_id must be the backend-resolved integer ID")
        if not 1 <= household_id <= 9223372036854775807:
            raise ValueError("household_id must be positive and within bigint range")
        self.db = db
        self.household_id = household_id

    def replace_latest(self, proposal: MealProposalToSave) -> SavedMealProposal:
        """One caller-owned transaction replaces only this kind/mode/household.

        Household locking also serializes concurrent proposal writers and FK
        inserts of cook logs. History referenced by either cook-log ID remains.
        A failed save/delete rolls back this SAVEPOINT, preserving the old plan.
        """
        data = MealProposalToSave.model_validate(proposal)
        with self.db.begin_nested():
            household = self.db.scalar(select(Household.id).where(Household.id == self.household_id).with_for_update())
            if household is None:
                raise ValueError('household does not exist')
            saved = self.save(data)
            cooked = select(CookLog.id).join(MealPlanItem, or_(
                CookLog.meal_plan_item_id == MealPlanItem.id, CookLog.suggestion_id == MealPlanItem.id,
            )).where(MealPlanItem.meal_plan_id == MealPlan.id).exists()
            # Kept cooked history is no longer an active proposal. Existing
            # completion checks expires_at; idempotent replay still runs first.
            self.db.execute(update(MealPlan).where(
                MealPlan.household_id == self.household_id, MealPlan.kind == data.kind, MealPlan.mode == data.mode,
                MealPlan.id != int(saved.plan_id),
            ).values(expires_at=datetime.now(timezone.utc)).execution_options(synchronize_session=False))
            self.db.execute(delete(MealPlan).where(
                MealPlan.household_id == self.household_id, MealPlan.kind == data.kind, MealPlan.mode == data.mode,
                MealPlan.id != int(saved.plan_id), ~cooked,
            ).execution_options(synchronize_session=False))
        return saved

    def get_latest(self, *, kind: str, mode: str, lock_household: bool = True) -> SavedMealProposal | None:
        if kind not in ('today', 'three_days') or mode not in ('normal', 'no_fire', 'no_cooking_water'):
            raise ValueError('Invalid internal plan kind/mode')
        # Default readers hold the parent across SELECTs. Snapshot readers may
        # opt out only inside a caller-owned REPEATABLE READ transaction.
        with self.db.no_autoflush:
            query = select(Household.id).where(Household.id == self.household_id)
            # Public-read preparation uses a caller-owned REPEATABLE READ, READ ONLY
            # transaction. MVCC keeps children coherent without a forbidden row lock.
            if lock_household:
                query = query.with_for_update(read=True)
            household = self.db.scalar(query)
            if household is None:
                return None
            pid = self.db.scalar(select(MealPlan.id).where(
                MealPlan.household_id == self.household_id, MealPlan.kind == kind, MealPlan.mode == mode,
            ).order_by(MealPlan.id.desc()).limit(1))
            return self.get_plan(str(pid)) if pid is not None else None

    def save(self, proposal: MealProposalToSave) -> SavedMealProposal:
        """Atomically flush parent/children; caller commits or rolls back.

        SQLAlchemy begin_nested() first flushes caller pending changes. Use a
        clean/flushed Session at this boundary. Failures roll back this savepoint
        and propagate; they are never disguised as normal not_found results.
        """
        # Revalidate copied/constructed model instances too; never trust AI data
        # or silently round to NUMERIC(4,1)/integer DB columns.
        data = MealProposalToSave.model_validate(proposal)
        with self.db.begin_nested():
            with self.db.no_autoflush:
                household = self.db.scalar(select(Household.id).where(
                    Household.id == self.household_id,
                ).with_for_update(read=True, key_share=True))
                if household is None:
                    raise ValueError("household does not exist")
                member_ids = {int(member_id) for item in data.items for alternative in item.alternatives
                              for member_id in alternative.member_ids}
                member_ids.update(int(mid) for item in data.items if item.calculation_snapshot is not None
                                  for mid in item.calculation_snapshot.member_ids)
                if member_ids:
                    members = dict(self.db.execute(select(FamilyMember.id, FamilyMember.age_group).where(
                        FamilyMember.household_id == self.household_id, FamilyMember.id.in_(member_ids),
                    # FOR SHARE also prevents a concurrent household_id UPDATE;
                    # KEY SHARE alone only protects deletion/key changes.
                    ).order_by(FamilyMember.id).with_for_update(read=True)).all())
                    if set(members) != member_ids:
                        raise ValueError("alternative members must belong to the authenticated household")
                    groups = {str(mid): age for mid, age in members.items()}
                    for item in data.items:
                        snapshot = item.calculation_snapshot
                        if isinstance(snapshot, CalculationSnapshotV2):
                            expected = age_group_counts(snapshot.member_ids, groups)
                            if snapshot.age_group_counts.model_dump() != expected:
                                raise ValueError('Main audience differs from proposal-time family')
                            by_recipe = {a.recipe_id: a.age_group_counts for a in snapshot.alternatives}
                            for alt in item.alternatives:
                                if by_recipe[alt.recipe_id].model_dump() != age_group_counts(alt.member_ids, groups):
                                    raise ValueError('Alternative audience differs from proposal-time family')
                self._validate_stock_snapshots(data)

            plan = MealPlan(
                household_id=self.household_id, kind=data.kind, mode=data.mode, status=data.status,
                message=data.message, cooking_water_ml=data.cooking_water_ml, expires_at=data.expires_at,
                requested_meals=9 if data.kind == "three_days" else None,
                planned_meals=len(data.items) if data.kind == "three_days" else None,
                items=[MealPlanItem(
                    recipe_id=int(item.recipe_id), servings=item.servings, rank=item.rank, day=item.day,
                    meal=item.meal, reason=item.reason,
                    calculation_snapshot=(item.calculation_snapshot.model_dump(mode='json')
                                          if item.calculation_snapshot is not None else null()),
                    alternatives=[MealPlanAlternative(
                        recipe_id=int(alternative.recipe_id), servings=alternative.servings,
                        display_reason=alternative.display_reason, members=[MealPlanAlternativeMember(
                            family_member_id=int(member_id),
                        ) for member_id in alternative.member_ids],
                    ) for alternative in item.alternatives],
                    stock_uses=[MealPlanStockUse(
                        stock_item_id=int(use.stock_id), stock_version=use.stock_version,
                        expected_stock_version=use.stock_version, stock_name=use.stock_name,
                        quantity=use.quantity, calculation_status=use.calculation_status, expires_on=use.expires_on,
                        expiry_precision=use.expiry_precision, unit_id=int(use.unit_id) if use.unit_id else None,
                    ) for use in item.stock_uses],
                ) for item in data.items],
                unfilled_slots=[MealPlanUnfilledSlot(day=slot.day, meal=slot.meal, reason_code=slot.reason_code)
                                for slot in data.unfilled_slots],
            )
            self.db.add(plan)
            self.db.flush()
            # Return scalar snapshots, not lazy ORM objects leaking outside the
            # household/session boundary. These IDs remain provisional to commit.
            saved = self.get_plan(str(plan.id))
            if saved is None:
                raise RuntimeError("saved proposal could not be read in the same transaction")
        return saved

    def _validate_stock_snapshots(self, data):
        uses = [use for item in data.items for use in item.stock_uses]
        if not uses:
            return
        ids = {int(use.stock_id) for use in uses}
        stocks = {row.id: row for row in self.db.scalars(select(StockItem).where(
            StockItem.household_id == self.household_id, StockItem.id.in_(ids),
        ).order_by(StockItem.id).with_for_update(read=True))}
        if stocks.keys() != ids:
            raise ValueError('Stock snapshots must belong to the authenticated household')
        cumulative = {}
        for item in data.items:
            counts = cumulative if data.kind == 'three_days' else {}
            for use in item.stock_uses:
                row = stocks[int(use.stock_id)]
                actual = (row.version, row.name, row.expires_on, row.expiry_precision,
                          str(row.unit_id) if row.unit_id is not None else None)
                if actual != (use.stock_version, use.stock_name, use.expires_on, use.expiry_precision, use.unit_id):
                    raise ValueError('Stock snapshot changed before persistence')
                if use.quantity is not None:
                    counts[row.id] = counts.get(row.id, 0) + use.quantity
                    if row.quantity_type != 'count' or counts[row.id] > row.quantity:
                        raise ValueError('Verified stock consumption exceeds known count inventory')

    def get_plan(self, plan_id: str) -> SavedMealProposal | None:
        numeric_id = int(_ID.validate_python(plan_id, strict=True))
        with self.db.no_autoflush:
            plan = self.db.scalar(select(MealPlan).where(
                MealPlan.id == numeric_id, MealPlan.household_id == self.household_id,
            ).options(
                selectinload(MealPlan.items).selectinload(MealPlanItem.alternatives)
                .selectinload(MealPlanAlternative.members),
                selectinload(MealPlan.items).selectinload(MealPlanItem.stock_uses),
                selectinload(MealPlan.unfilled_slots),
            ).execution_options(populate_existing=True))
            if plan is None:
                return None
            self._check_member_scope(plan.items)
            items = sorted(plan.items, key=lambda item: (item.rank or 0, item.day or 0,
                                                         _MEAL_ORDER.get(item.meal, 0)))
            slots = sorted(plan.unfilled_slots, key=lambda slot: (slot.day, _MEAL_ORDER[slot.meal]))
            return SavedMealProposal(
                plan_id=str(plan.id), kind=plan.kind, mode=plan.mode, status=plan.status,
                requested_meals=plan.requested_meals, planned_meals=plan.planned_meals,
                message=plan.message, cooking_water_ml=plan.cooking_water_ml, expires_at=plan.expires_at,
                created_at=plan.created_at, items=tuple(self._suggestion(item) for item in items),
                unfilled_slots=tuple(MealUnfilledSlot(day=slot.day, meal=slot.meal, reason_code=slot.reason_code)
                                     for slot in slots),
            )

    def get_suggestion(self, suggestion_id: str, *, recipe_id: str | None = None) -> SavedMealSuggestion | None:
        numeric_id = int(_ID.validate_python(suggestion_id, strict=True))
        statement = select(MealPlanItem).join(MealPlan).where(
            MealPlanItem.id == numeric_id, MealPlan.household_id == self.household_id,
        )
        if recipe_id is not None:
            statement = statement.where(MealPlanItem.recipe_id == int(_ID.validate_python(recipe_id, strict=True)))
        with self.db.no_autoflush:
            item = self.db.scalar(statement.options(
                selectinload(MealPlanItem.alternatives).selectinload(MealPlanAlternative.members),
                selectinload(MealPlanItem.stock_uses),
            ).execution_options(populate_existing=True))
            if item is not None:
                self._check_member_scope((item,))
            return self._suggestion(item) if item is not None else None

    def _check_member_scope(self, items) -> None:
        member_ids = {member.family_member_id for item in items for alternative in item.alternatives
                      for member in alternative.members}
        if member_ids:
            owned = set(self.db.scalars(select(FamilyMember.id).where(
                FamilyMember.household_id == self.household_id, FamilyMember.id.in_(member_ids),
            )))
            if owned != member_ids:
                raise ValueError("stored alternative members do not belong to the authenticated household")
        stock_ids = {use.stock_item_id for item in items for use in item.stock_uses if use.stock_item_id is not None}
        if stock_ids:
            owned = set(self.db.scalars(select(StockItem.id).where(
                StockItem.household_id == self.household_id, StockItem.id.in_(stock_ids),
            )))
            if owned != stock_ids:
                raise ValueError('Stored stock references do not belong to the authenticated household')

    def _read_snapshot(self, item: MealPlanItem) -> StoredCalculationSnapshot | None:
        if item.calculation_snapshot is None:
            return None
        try:
            snapshot = _SNAPSHOT.validate_json(json.dumps(item.calculation_snapshot))
        except (ValueError, TypeError):
            raise ValueError('Invalid stored calculation snapshot') from None
        ids = {int(mid) for mid in snapshot.member_ids}
        # Deleted IDs stay in immutable JSON, but are not returned. Existing
        # foreign-household IDs indicate corrupt data and must not be exposed.
        members = dict(self.db.execute(select(FamilyMember.id, FamilyMember.household_id).where(
            FamilyMember.id.in_(ids),
        )).all()) if ids else {}
        if any(hid != self.household_id for hid in members.values()):
            raise ValueError('Snapshot members must belong to authenticated household')
        return snapshot.model_copy(update={'member_ids': tuple(mid for mid in snapshot.member_ids
                                                              if int(mid) in members)})

    def _suggestion(self, item: MealPlanItem) -> SavedMealSuggestion:
        snapshot = self._read_snapshot(item)
        audiences = {}
        if isinstance(snapshot, CalculationSnapshotV2):
            audiences = {a.recipe_id: a.age_group_counts for a in snapshot.alternatives}
            ids = [str(a.recipe_id) for a in item.alternatives]
            if len(set(ids)) != len(ids) or set(audiences) != set(ids):
                raise ValueError('Stored alternative audience does not match saved dishes')
        return SavedMealSuggestion(
            suggestion_id=str(item.id), plan_id=str(item.meal_plan_id), recipe_id=str(item.recipe_id),
            rank=item.rank, day=item.day, meal=item.meal, servings=item.servings, reason=item.reason,
            calculation_snapshot=snapshot,
            age_group_counts=snapshot.age_group_counts if isinstance(snapshot, CalculationSnapshotV2) else None,
            stock_uses=tuple(SavedStockUse(
                stock_id=str(use.stock_item_id) if use.stock_item_id is not None else None,
                stock_version=use.stock_version,
                expected_stock_version=(use.expected_stock_version if use.expected_stock_version is not None
                                        else use.stock_version),
                stock_name=use.stock_name, quantity=use.quantity,
                calculation_status=use.calculation_status, expires_on=use.expires_on,
                expiry_precision=use.expiry_precision, unit_id=str(use.unit_id) if use.unit_id is not None else None,
            ) for use in sorted(item.stock_uses, key=lambda use: use.id)),
            alternatives=tuple(SavedMealAlternative(
                recipe_id=str(alternative.recipe_id), servings=alternative.servings,
                age_group_counts=audiences.get(str(alternative.recipe_id)),
                display_reason=alternative.display_reason,
                member_ids=tuple(str(member.family_member_id) for member in
                                 sorted(alternative.members, key=lambda member: member.family_member_id)),
            ) for alternative in sorted(item.alternatives, key=lambda alternative: alternative.id)),
        )
