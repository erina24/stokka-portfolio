"""Reviewable public saved-meal GET projection; no generation or quantity recalculation.

Recipe names/attributes come from current masters in the SAME read snapshot.
Servings, quantities, shortages, cooking water and audiences come only from storage.
"""

from datetime import date, datetime, timezone

from sqlalchemy import select

from core.errors import ApiException
from models import Unit
from schemas.recipe_detail import RecipeDetailShortage
from schemas.saved_meals import (
    SavedAlternative,
    SavedPlanProposal,
    SavedPlanResponse,
    SavedPlannedMeal,
    SavedStockUse,
    SavedTodayMeal,
    SavedTodayProposal,
    SavedTodayResponse,
)
from services.meal_proposal_read import MealProposalReadService
from services.meal_snapshot_display import snapshot_additional_ingredients
from services.recipe_search_service import load_recipe_masters


class MealProposalPublicReadService:
    def __init__(self, session_factory=None):
        self.reader = MealProposalReadService(session_factory=session_factory)

    def get_today(self, user) -> SavedTodayResponse:
        return self._get(user, kind="today", mode="normal")

    def get_plan(self, user, *, mode: str) -> SavedPlanResponse:
        return self._get(user, kind="three_days", mode=mode)

    def _get(self, user, *, kind, mode):
        with self.reader.read_snapshot(user, kind=kind, mode=mode) as (db, result):
            response_type = SavedTodayResponse if kind == "today" else SavedPlanResponse
            plan = result.proposal
            if plan is None:
                return response_type(status="not_created", proposal=None)
            if plan.expires_at is not None and plan.expires_at <= datetime.now(timezone.utc):
                raise ApiException(409, "SUGGESTION_EXPIRED", "提案が更新されています。もう一度ご確認ください")
            ids = {int(item.recipe_id) for item in plan.items}
            ids.update(int(a.recipe_id) for item in plan.items for a in item.alternatives)
            recipes = {r.id: r for r in load_recipe_masters(db, ids)} if ids else {}
            unit_ids = {int(u.unit_id) for item in plan.items for u in item.stock_uses if u.unit_id is not None}
            units = dict(db.execute(select(Unit.id, Unit.code).where(Unit.id.in_(unit_ids))).all()) if unit_ids else {}
            if set(units) != unit_ids:
                raise ValueError("Saved stock unit master is missing")
            cooking = {s.suggestion_id: s for s in result.cooking_states}
            items = []
            for item in plan.items:
                recipe = recipes[item.recipe_id]
                snapshot = item.calculation_snapshot
                state = cooking[item.suggestion_id]
                uses = sorted(item.stock_uses, key=lambda u: (u.expires_on is None, u.expires_on or date.max))
                values = dict(
                    suggestion_id=item.suggestion_id,
                    recipe_id=item.recipe_id,
                    recipe_name=recipe.name,
                    servings=item.servings,
                    age_group_counts=item.age_group_counts,
                    cooking_minutes=recipe.cook_minutes,
                    reason=item.reason,
                    nutrition_groups=[
                        code
                        for code, active in (
                            ("staple", recipe.has_staple),
                            ("protein", recipe.has_protein),
                            ("vegetable", recipe.has_vegetable),
                        )
                        if active
                    ],
                    no_fire=not recipe.uses_fire and not recipe.uses_microwave,
                    no_cooking_water=not recipe.uses_cooking_water and recipe.cooking_water_ml == 0,
                    member_ids=None if snapshot is None else list(snapshot.member_ids),
                    stock_uses=[
                        SavedStockUse(
                            stock_id=u.stock_id,
                            stock_version=(
                                u.expected_stock_version if u.expected_stock_version is not None else u.stock_version
                            ),
                            stock_name=u.stock_name,
                            quantity=u.quantity,
                            unit_code=units.get(int(u.unit_id)) if u.unit_id is not None else None,
                            expires_on=u.expires_on,
                            expiry_precision=u.expiry_precision,
                            calculation_status=u.calculation_status,
                        )
                        for u in uses
                    ],
                    additional_ingredients=snapshot_additional_ingredients(db, snapshot),
                    shortages=None
                    if snapshot is None
                    else [RecipeDetailShortage.model_validate(s.model_dump()) for s in snapshot.shortages],
                    cooking_water_ml=None if snapshot is None else snapshot.cooking_water_ml,
                    alternatives=[
                        SavedAlternative(
                            recipe_id=a.recipe_id,
                            recipe_name=recipes[a.recipe_id].name,
                            servings=a.servings,
                            member_ids=list(a.member_ids),
                            age_group_counts=a.age_group_counts,
                            display_reason=a.display_reason,
                        )
                        for a in item.alternatives
                    ],
                    is_cooked=state.is_cooked,
                    cooked_at=state.cooked_at,
                    snapshot_notice=(
                        "主料理の対象者・追加材料・不足量・1食の調理水量は保存されていません。"
                        if snapshot is None
                        else "対象者・追加材料・不足量・1食の調理水量は提案時の計算情報です。"
                    )
                    + "料理名・調理時間・調理条件は現在のレシピマスターです。",
                )
                items.append(
                    SavedTodayMeal(rank=item.rank, **values)
                    if kind == "today"
                    else SavedPlannedMeal(day=item.day, meal=item.meal, **values)
                )
            common = dict(
                plan_id=plan.plan_id,
                created_at=plan.created_at,
                expires_at=plan.expires_at,
                message=plan.message,
                status=plan.status,
                kind=kind,
                mode=mode,
            )
            proposal = (
                SavedTodayProposal(suggestions=items, **common)
                if kind == "today"
                else SavedPlanProposal(
                    requested_meals=plan.requested_meals,
                    planned_meals=plan.planned_meals,
                    cooking_water_ml=plan.cooking_water_ml,
                    meals=items,
                    unfilled_slots=[s.model_dump() for s in plan.unfilled_slots],
                    **common,
                )
            )
            response = response_type(status="saved", proposal=proposal)
            response.model_dump_json()  # Fail serialization before Session cleanup/HTTP response.
            return response
