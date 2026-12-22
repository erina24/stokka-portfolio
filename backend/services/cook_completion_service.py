"""「作った」で在庫を減らす(#135・API設計 §7-6・DB設計 4-16・4-17)。

流れ:
1. 同じ家庭・同じ idempotency_key の記録があれば、在庫を見ずにその記録から1回目の返事を作る
   (内容がちがえば 409 IDEMPOTENCY_CONFLICT)
2. 提案(suggestion_id = meal_plan_items.id)を家庭でしぼって読む。ない・レシピがちがう → 404
3. その1食の割り当て(meal_plan_stock_uses)の在庫を FOR UPDATE でロックし、
   提案のときの version・画面が送った version と今の version をくらべる。ちがえば 409 STOCK_CONFLICT
4. 期限が近い順に、数で管理する在庫を減らす(0 より下にしない。足りない分は shortages に入れる)。
   大袋は画面で選んだ残量に直す
5. cook_logs・cook_log_items に「そのときの値」を残し、在庫の更新といっしょに1回で commit する

減らす個数は、提案を保存したときの整数(meal_plan_stock_uses.quantity)をそのまま使う。
ここで計算し直さない(レシピ詳細と「作った」で別の割り当てを使わないため。API設計 §7-5)。
"""

import hashlib
import json
from datetime import date, datetime, timezone

from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from psycopg import Error as DriverError
from sqlalchemy.orm import Session, selectinload

from core.errors import ApiException, INTERNAL_SERVER_ERROR_MESSAGE
from models import CookLog, CookLogItem, Household, MealPlan, MealPlanItem, MealPlanStockUse, StockItem, Unit
from schemas.cook_completion import (
    CookCompleteRequest,
    CookCompleteResponse,
    CookShortage,
    UpdatedBulkStock,
    UpdatedCountStock,
)

_MAX_BIGINT = 9223372036854775807


def _not_found() -> ApiException:
    return ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")


def _stock_conflict() -> ApiException:
    return ApiException(409, "STOCK_CONFLICT", "在庫が更新されています。もう一度確かめてください")


def _validation(field: str, message: str) -> ApiException:
    return ApiException(422, "VALIDATION_ERROR", "入力内容を確認してください", [{"field": field, "message": message}])


def recipe_database_id(recipe_id: str) -> int | None:
    """URL のレシピ ID を DB の ID にする。bigint に入らない ID は、ないのと同じ(在庫 API と同じ考え)"""
    significant = recipe_id.lstrip("0") or "0"
    if len(significant) > 19 or int(significant) > _MAX_BIGINT:
        return None
    return int(significant)


def request_hash(recipe_id: int, request: CookCompleteRequest) -> str:
    """送られた内容のハッシュ。並び順だけがちがうときは同じ内容と見る"""
    body = {
        "recipe_id": str(recipe_id),
        "suggestion_id": request.suggestion_id,
        "expected_stock_versions": sorted((v.stock_id, v.version) for v in request.expected_stock_versions),
        "bulk_remaining_updates": sorted((b.stock_id, b.remaining_level) for b in request.bulk_remaining_updates),
    }
    text = json.dumps(body, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _expiry_order(stock: StockItem) -> tuple:
    # 期限が近い順。期限なしは最後(在庫一覧の nulls_last と同じ)。同じ日は ID の小さい順
    return (stock.expires_on is None, stock.expires_on or date.max, stock.id)


class CookCompletionService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def complete(self, household_id: int, recipe_id: int, request: CookCompleteRequest) -> CookCompleteResponse:
        digest = request_hash(recipe_id, request)
        try:
            replay = self._replay(household_id, request.idempotency_key, digest)
            if replay is not None:
                return replay
            result = self._complete_first_time(household_id, recipe_id, request, digest)
            if isinstance(result, CookCompleteResponse):
                self.db.rollback()  # ロックを待つあいだに、同じキーが先に保存されていた
                return result
            self.db.commit()
            return self._response(self.db.get(CookLog, result, populate_existing=True))
        except IntegrityError:
            # 同じキーが同時に2回届いたとき、あとの方は UNIQUE で止まる → 先に保存された結果を返す
            try:
                self.db.rollback()
                replay = self._replay(household_id, request.idempotency_key, digest)
            except (SQLAlchemyError, DriverError):
                raise ApiException(500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE) from None
            if replay is None:
                raise ApiException(500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE) from None
            return replay
        except (SQLAlchemyError, DriverError):
            try:
                self.db.rollback()
            except (SQLAlchemyError, DriverError):
                pass
            # Handled boundary: Uvicorn must not log SQL text or parameters.
            raise ApiException(500, "INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE) from None
        except Exception:
            self.db.rollback()
            raise

    # ---- 送り直し ----

    def _replay(self, household_id: int, key: str, digest: str) -> CookCompleteResponse | None:
        log = self.db.scalar(
            select(CookLog)
            .where(CookLog.household_id == household_id, CookLog.idempotency_key == key)
            .options(selectinload(CookLog.items))
            .execution_options(populate_existing=True)
        )
        if log is None:
            return None
        if log.request_hash != digest:
            raise ApiException(409, "IDEMPOTENCY_CONFLICT", "同じ操作が別の内容で送られました。画面を開き直してください")
        return self._response(log)

    def _response(self, log: CookLog) -> CookCompleteResponse:
        """今の在庫は見ずに、記録した「そのときの値」だけで返事を作る(DB設計 4-17)"""
        unit_ids = {item.unit_id for item in log.items if item.unit_id is not None}
        units = dict(self.db.execute(select(Unit.id, Unit.code).where(Unit.id.in_(unit_ids))).all()) if unit_ids else {}
        updated: list[UpdatedCountStock | UpdatedBulkStock] = []
        shortages: list[CookShortage] = []
        for item in log.items:
            stock_id = str(item.stock_item_id)
            unit_code = units.get(item.unit_id)
            if item.version_after is not None:
                if item.remaining_level_after is not None:
                    updated.append(UpdatedBulkStock(
                        stock_id=stock_id, version=item.version_after, remaining_level=item.remaining_level_after,
                    ))
                else:
                    updated.append(UpdatedCountStock(
                        stock_id=stock_id, version=item.version_after, quantity=item.quantity_after,
                        unit_code=unit_code,
                    ))
            if item.reason_code is not None:
                shortages.append(CookShortage(
                    stock_id=stock_id, requested_quantity=item.requested_quantity,
                    actually_deducted_quantity=item.deducted_quantity, shortage_quantity=item.shortage_quantity,
                    unit_code=unit_code, reason_code=item.reason_code,
                ))
        return CookCompleteResponse(
            completion_id=str(log.id), status="completed", suggestion_id=str(log.suggestion_id),
            updated_stocks=updated, shortages=shortages,
        )

    # ---- はじめての「作った」 ----

    def _complete_first_time(
        self, household_id: int, recipe_id: int, request: CookCompleteRequest, digest: str,
    ) -> int | CookCompleteResponse:
        # Same order as proposal replacement/family invalidation. Serializes
        # even empty/unknown allocations, where stock locks alone are insufficient.
        if self.db.scalar(select(Household.id).where(Household.id == household_id).with_for_update()) is None:
            raise _not_found()
        replay = self._replay(household_id, request.idempotency_key, digest)
        if replay is not None:
            return replay
        item = self._suggestion(household_id, recipe_id, request.suggestion_id)
        cooked = self.db.scalar(select(CookLog.id).where(CookLog.household_id == household_id,
                                                        CookLog.suggestion_id == item.id).limit(1))
        if cooked is not None:
            raise ApiException(409, 'SUGGESTION_ALREADY_COOKED', 'この食事は調理済みです。もう一度作る場合は新しく提案してください')
        expires_at = item.meal_plan.expires_at
        if expires_at is not None and expires_at <= datetime.now(timezone.utc):
            raise ApiException(409, "SUGGESTION_EXPIRED", "提案の期限が切れました。もう一度提案してください")

        # その1食の割り当てを在庫ごとにまとめる(同じ在庫を2つの材料で使うこともある)
        planned: dict[int, dict] = {}
        for use in item.stock_uses:
            if use.stock_item_id is None:
                raise _stock_conflict()  # 提案のあとで在庫が消された
            version = (use.expected_stock_version if item.meal_plan.kind == 'three_days'
                       and use.expected_stock_version is not None else use.stock_version)
            entry = planned.setdefault(use.stock_item_id, {"version": version, "quantity": 0})
            if entry["version"] != version:
                raise _stock_conflict()
            if use.calculation_status != "verified" or use.quantity is None or entry["quantity"] is None:
                entry["quantity"] = None  # 計算できない物を 0 と見なさない
            else:
                entry["quantity"] += use.quantity

        # 減らす在庫をロックしてから version をくらべる(くらべてから減らすまでに、ほかの人に変えさせない)
        stocks = list(self.db.scalars(
            select(StockItem)
            .where(StockItem.household_id == household_id, StockItem.id.in_(planned))
            .order_by(StockItem.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )) if planned else []
        # 同じキーが同時に届いたとき、あとの方はロックを待つ。待ったあとで、先に保存された結果があればそれを返す
        replay = self._replay(household_id, request.idempotency_key, digest)
        if replay is not None:
            return replay
        if len(stocks) != len(planned):
            raise _stock_conflict()
        for stock in stocks:
            if planned[stock.id]["version"] != stock.version:
                raise _stock_conflict()

        bulk_ids = {s.id for s in stocks if s.quantity_type == "bulk"}
        unknown_ids = {s.id for s in stocks if s.quantity_type == "count" and planned[s.id]["quantity"] is None}
        targets = {s.id for s in stocks} - unknown_ids
        expected = {int(v.stock_id): v.version for v in request.expected_stock_versions}
        levels = {int(b.stock_id): b.remaining_level for b in request.bulk_remaining_updates}
        if set(expected) != targets:
            raise _validation("expected_stock_versions", "減らす在庫と、残量を直す大袋の version をすべて送ってください")
        if set(levels) != bulk_ids:
            raise _validation("bulk_remaining_updates", "大袋は、使ったあとの残量を選んでください")
        if any(stock.version != expected[stock.id] for stock in stocks if stock.id in targets):
            raise _stock_conflict()

        log = CookLog(
            household_id=household_id, meal_plan_item_id=item.id, recipe_id=item.recipe_id,
            servings=item.servings, suggestion_id=item.id, idempotency_key=request.idempotency_key,
            request_hash=digest,
        )
        advances = []
        for stock in sorted(stocks, key=_expiry_order):
            before = stock.version
            log.items.append(self._apply(stock, planned[stock.id], levels.get(stock.id)))
            if stock.version != before:
                advances.append((stock.id, before, stock.version))
        self.db.add(log)
        self.db.flush()
        if item.meal_plan.kind == 'three_days':
            cooked = select(CookLog.id).where(CookLog.household_id == household_id,
                                              CookLog.suggestion_id == MealPlanItem.id).exists()
            pending = select(MealPlanItem.id).where(MealPlanItem.meal_plan_id == item.meal_plan_id, ~cooked)
            for stock_id, before, after in advances:
                self.db.execute(update(MealPlanStockUse).where(
                    MealPlanStockUse.meal_plan_item_id.in_(pending),
                    MealPlanStockUse.stock_item_id == stock_id,
                    func.coalesce(MealPlanStockUse.expected_stock_version, MealPlanStockUse.stock_version) == before,
                ).values(expected_stock_version=after).execution_options(synchronize_session=False))
        return log.id

    def _suggestion(self, household_id: int, recipe_id: int, suggestion_id: str) -> MealPlanItem:
        # 他の家庭の提案・レシピのちがう提案は、ないのと同じ 404(API設計 1-3)
        item = self.db.scalar(
            select(MealPlanItem)
            .join(MealPlan)
            .where(MealPlanItem.id == int(suggestion_id), MealPlan.household_id == household_id,
                   MealPlanItem.recipe_id == recipe_id)
            .options(selectinload(MealPlanItem.stock_uses), selectinload(MealPlanItem.meal_plan))
            .with_for_update(of=MealPlanItem)
            .execution_options(populate_existing=True)
        )
        if item is None:
            raise _not_found()
        return item

    @staticmethod
    def _apply(stock: StockItem, plan: dict, level: str | None) -> CookLogItem:
        if stock.quantity_type == "bulk":
            stock.remaining_level = level
            stock.version += 1
            return CookLogItem(
                stock_item_id=stock.id, remaining_level_after=level, version_after=stock.version,
            )
        requested = plan["quantity"]
        if requested is None:
            # 使う量がわからない → 減らさない。足りない数も null(0 にしない)
            return CookLogItem(stock_item_id=stock.id, unit_id=stock.unit_id, reason_code="CALCULATION_UNKNOWN")
        deducted = min(stock.quantity, requested)
        shortage = requested - deducted
        stock.quantity -= deducted  # 0 より下にしない
        stock.version += 1
        return CookLogItem(
            stock_item_id=stock.id, requested_quantity=requested, deducted_quantity=deducted,
            shortage_quantity=shortage, quantity_after=stock.quantity, version_after=stock.version,
            unit_id=stock.unit_id, reason_code="INSUFFICIENT_STOCK" if shortage > 0 else None,
        )
