"""Authenticated detail projection using the persisted per-meal calculation snapshot.

Read-only: caller owns a coherent read transaction. Master data is current;
stock uses and servings come from the selected stored meal, never reallocated.
No generation, persistence, completion, quota use or fixed expiry policy.
"""

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.errors import ApiException
from models import MealPlan, MealPlanItem, MealPlanStockUse, StockItem, Unit
from schemas.recipe_detail import (
    RecipeDetailAlternative, RecipeDetailIngredient, RecipeDetailResponse,
    RecipeDetailStockUse, RecipeDetailSuggestedAlternative, RecipeSuggestionContext, RecipeDetailShortage,
)
from services.account_repository import SqlAccountRepository
from services.meal_display import format_quantity, load_unit_names
from services.meal_snapshot_display import snapshot_additional_ingredients
from services.meal_proposal_storage import MealProposalStore
from services.recipe_detail_service import RecipeDetailService


def _missing():
    return ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")


def _quantity_text(amount: Decimal | None, label: str | None) -> str | None:
    if amount is None or label is None:
        return None
    return format_quantity(amount, label)


class RecipeDetailPublicService:
    def __init__(self, db: Session):
        self.db = db

    def get_public(self, recipe_id: str, *, user_uid: str,
                   suggestion_id: str | None = None) -> RecipeDetailResponse:
        context = None
        with self.db.no_autoflush:
            if suggestion_id is not None:
                context = self._context(user_uid, recipe_id, suggestion_id)
            master = RecipeDetailService(self.db).get(recipe_id)
            if master is None:
                raise _missing()
            recipe = master.recipe
            unit_codes = {ingredient.unit_code for ingredient in recipe.ingredients if ingredient.unit_code is not None}
            unit_names = load_unit_names(self.db, unit_codes)
            alternatives = {alternative.id: alternative for alternative in master.alternatives}
            return RecipeDetailResponse(
                recipe_id=recipe.id, name=recipe.name, cooking_minutes=recipe.cook_minutes,
                servings=recipe.servings, cooking_method=recipe.cooking_method,
                cooking_water_ml=recipe.cooking_water_ml,
                ingredients=[RecipeDetailIngredient(
                    ingredient_id=ingredient.id, name=ingredient.name,
                    quantity_text=_quantity_text(ingredient.amount, unit_names.get(ingredient.unit_code)),
                    amount=ingredient.amount, unit_code=ingredient.unit_code, from_stock=ingredient.from_stock,
                    category_major_code=ingredient.category_major_code, category_minor_code=ingredient.category_minor_code,
                ) for ingredient in recipe.ingredients],
                steps=recipe.steps, note=recipe.note, can_be_main_meal=recipe.can_be_main_meal,
                uses_fire=recipe.uses_fire, uses_microwave=recipe.uses_microwave,
                uses_cooking_water=recipe.uses_cooking_water, tags=recipe.tags,
                alternatives=[RecipeDetailAlternative(
                    recipe_id=relation.alternative_recipe_id, name=alternatives[relation.alternative_recipe_id].name,
                    servings=alternatives[relation.alternative_recipe_id].servings,
                    cooking_minutes=alternatives[relation.alternative_recipe_id].cook_minutes,
                    dislike_tag_code=relation.dislike_tag_code,
                ) for relation in master.alternative_relations],
                suggestion=context,
            )

    def _context(self, uid: str, recipe_id: str, suggestion_id: str) -> RecipeSuggestionContext:
        account = SqlAccountRepository(self.db).find_by_uid(uid)
        if account is None:
            raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
        # Reuse stored alternative/member ownership validation. This returns
        # only a household-owned item whose MAIN recipe matches the URL.
        saved = MealProposalStore(self.db, account.household_id).get_suggestion(suggestion_id, recipe_id=recipe_id)
        if saved is None:
            raise _missing()
        plan = self.db.execute(select(MealPlan.kind, MealPlan.mode, MealPlan.expires_at).join(MealPlanItem).where(
            MealPlanItem.id == int(suggestion_id), MealPlanItem.recipe_id == int(recipe_id),
            MealPlan.household_id == account.household_id,
        )).one_or_none()
        if plan is None:
            raise _missing()
        if plan.expires_at is not None and plan.expires_at <= datetime.now(timezone.utc):
            raise ApiException(409, "SUGGESTION_EXPIRED", "提案が更新されています。もう一度ご確認ください")
        rows = self.db.execute(select(
            MealPlanStockUse.stock_item_id,
            func.coalesce(MealPlanStockUse.expected_stock_version, MealPlanStockUse.stock_version).label("stock_version"),
            MealPlanStockUse.stock_name,
            MealPlanStockUse.expires_on, MealPlanStockUse.expiry_precision, MealPlanStockUse.quantity,
            MealPlanStockUse.calculation_status, Unit.code.label("unit_code"),
            StockItem.household_id.label("stock_household_id"),
        ).join(MealPlanItem, MealPlanStockUse.meal_plan_item_id == MealPlanItem.id)
          .join(MealPlan, MealPlanItem.meal_plan_id == MealPlan.id)
          .outerjoin(Unit, MealPlanStockUse.unit_id == Unit.id)
          .outerjoin(StockItem, MealPlanStockUse.stock_item_id == StockItem.id)
          .where(MealPlanItem.id == int(suggestion_id), MealPlan.household_id == account.household_id)
          .order_by(MealPlanStockUse.expires_on.asc().nulls_last(), MealPlanStockUse.id)).all()
        uses = []
        for row in rows:
            # The FK alone does not enforce household ownership. Fail closed on
            # corrupt cross-household references, including the saved name.
            if row.stock_item_id is not None and row.stock_household_id != account.household_id:
                raise ValueError("stock snapshot references another household")
            uses.append(RecipeDetailStockUse(
                stock_id=str(row.stock_item_id) if row.stock_item_id is not None else None,
                stock_version=row.stock_version, stock_name=row.stock_name, expires_on=row.expires_on,
                expiry_precision=row.expiry_precision, quantity=row.quantity, unit_code=row.unit_code,
                calculation_status=row.calculation_status,
            ))
        snapshot = saved.calculation_snapshot
        additional_ingredients = snapshot_additional_ingredients(self.db, snapshot)
        return RecipeSuggestionContext(
            suggestion_id=saved.suggestion_id, recipe_id=saved.recipe_id, kind=plan.kind, mode=plan.mode,
            servings=saved.servings, stock_uses=uses, age_group_counts=saved.age_group_counts,
            alternatives=[RecipeDetailSuggestedAlternative(
                recipe_id=alternative.recipe_id, servings=alternative.servings, age_group_counts=alternative.age_group_counts,
                member_ids=list(alternative.member_ids), display_reason=alternative.display_reason,
            ) for alternative in saved.alternatives],
            member_ids=None if snapshot is None else list(snapshot.member_ids),
            additional_ingredients=additional_ingredients,
            shortages=None if snapshot is None else [
                RecipeDetailShortage.model_validate(item.model_dump()) for item in snapshot.shortages],
            cooking_water_ml=None if snapshot is None else snapshot.cooking_water_ml,
            snapshot_notice=("主料理の対象者・追加材料・不足量・1食の調理水量は保存されていません。"
                             "材料・手順と登録人数分の水量は現在のレシピマスターです。" if snapshot is None else
                             "対象者・追加材料・不足量・1食の調理水量は提案時の計算情報です。"
                             "材料・手順と登録人数分の水量は現在のレシピマスターです。"),
        )
