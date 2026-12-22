"""Stock persistence using the existing models and DB masters; no fixed masters.

IDs and master foreign keys are converted at this boundary. All stock queries
are scoped to the authenticated household. PATCH uses an atomic version check.
Usage tags (#134) are written in the same transaction as the stock.
"""

from decimal import Decimal

from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy import delete, func, insert, null, select, update
from sqlalchemy.orm import Session

from core.errors import ApiException
from models import (
    Category, Household, ItemTemplate, StockItem, StockItemTag, StockTag, StorageLocation, Subcategory, Unit,
)
from schemas.stock import StockCreateRequest, StockPatchRequest, StockResponse
from schemas.stock_tags import StockTagResponse
from services.entitlement_service import get_entitlement

# 1家庭のタグの数の上限(API設計 §3-6 の合意・12/5)
TAGS_PER_HOUSEHOLD = 50


class StockService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _master(self, model, code: str | None, field: str):
        if code is None:
            return None
        master = self.db.scalar(select(model).where(model.code == code))
        if master is None:
            raise ApiException(422, "VALIDATION_ERROR", "入力内容を確認してください", [
                {"field": field, "message": "登録されている選択肢を指定してください"},
            ])
        return master

    def create(self, household_id: int, request: StockCreateRequest) -> StockResponse:
        try:
            template_id = None
            if request.template_id is not None:
                # Protect the reference until INSERT/commit; a concurrent delete
                # then applies ON DELETE SET NULL after this transaction ends.
                template_id = self.db.scalar(select(ItemTemplate.id).where(
                    ItemTemplate.id == self._database_id(request.template_id),
                ).with_for_update(read=True, key_share=True))
                if template_id is None:
                    raise ApiException(422, "VALIDATION_ERROR", "入力内容を確認してください", [
                        {"field": "template_id", "message": "登録されているひな形を指定してください"},
                    ])
            category = self._master(Category, request.category_major_code, "category_major_code")
            minor = self._master(Subcategory, request.category_minor_code, "category_minor_code")
            unit = self._master(Unit, request.unit_code, "unit_code")
            location = self._master(StorageLocation, request.storage_location_code, "storage_location_code")
            if minor is not None and minor.category_id != category.id:
                raise ApiException(422, "VALIDATION_ERROR", "入力内容を確認してください", [
                    {"field": "category_minor_code", "message": "選択した大分類に属する小分類を指定してください"},
                ])

            if request.tags:
                self._require_paid_features(household_id)

            values = request.model_dump(exclude={
                "category_major_code", "category_minor_code", "unit_code", "storage_location_code", "template_id",
                "tags",
            })
            if request.content_amount is not None:
                values["content_amount"] = Decimal(str(request.content_amount))
            # Preserve explicit nulls instead of INSERT defaults ('day' and
            # 'best_before'). Core UPDATE below already writes None as SQL NULL.
            for field in ("expiry_precision", "expiry_type"):
                if values[field] is None:
                    values[field] = null()
            item = StockItem(
                household_id=household_id,
                category_id=category.id,
                subcategory_id=minor.id if minor else None,
                unit_id=unit.id if unit else None,
                storage_location_id=location.id if location else None,
                item_template_id=template_id,
                **values,
            )
            self.db.add(item)
            self.db.flush()
            self.db.refresh(item)
            if request.tags:
                self._replace_tags(household_id, item.id, request.tags)
            result = self._to_response((
                item, category.code, minor.code if minor else None,
                unit.code if unit else None, location.code if location else None,
            ), self._tag_names([item.id]).get(item.id, []))
            # Validate the complete response before committing the insert.
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise

    @staticmethod
    def _select_stock():
        return (
            select(StockItem, Category.code, Subcategory.code, Unit.code, StorageLocation.code)
            .join(Category, StockItem.category_id == Category.id)
            .outerjoin(Subcategory, StockItem.subcategory_id == Subcategory.id)
            .outerjoin(Unit, StockItem.unit_id == Unit.id)
            .outerjoin(StorageLocation, StockItem.storage_location_id == StorageLocation.id)
        )

    def _require_paid_features(self, household_id: int) -> None:
        """タグを付ける・外す・入れかえるのは有料の機能(#124 の共通の判定)。見るだけなら いつでも できる。"""
        if not get_entitlement(self.db, household_id).paid_features_enabled:
            raise ApiException(403, "PAID_FEATURE_REQUIRED", "この機能は、お試し期間中か、有料プランで使えます")

    def _tag_names(self, stock_ids: list[int]) -> dict[int, list[str]]:
        """在庫ごとのタグの名前。順番は stock_tags.id の順(作った順)。"""
        if not stock_ids:
            return {}
        names: dict[int, list[str]] = {}
        rows = self.db.execute(
            select(StockItemTag.stock_item_id, StockTag.name)
            .join(StockTag, StockItemTag.tag_id == StockTag.id)
            .where(StockItemTag.stock_item_id.in_(stock_ids))
            .order_by(StockTag.id)
        )
        for stock_id, name in rows:
            names.setdefault(stock_id, []).append(name)
        return names

    def _replace_tags(self, household_id: int, stock_id: int, names: list[str]) -> None:
        """在庫のタグを丸ごと入れかえる。新しい名前は stock_tags に作り、あるものは使い回す。

        外したタグは stock_tags から消さない(候補として残す)。
        同時に登録されても1家庭50個を超えないように、家庭の行をロックしてから数える。
        (FOR NO KEY UPDATE なので、ほかの在庫の登録・更新はふだんどおり進む)
        """
        self.db.execute(
            select(Household.id).where(Household.id == household_id).with_for_update(key_share=True)
        )
        tag_ids = dict(self.db.execute(
            select(StockTag.name, StockTag.id).where(
                StockTag.household_id == household_id, StockTag.name.in_(names),
            )
        ).all()) if names else {}
        new_names = [name for name in names if name not in tag_ids]
        if new_names:
            count = self.db.scalar(
                select(func.count()).select_from(StockTag).where(StockTag.household_id == household_id)
            )
            if count + len(new_names) > TAGS_PER_HOUSEHOLD:
                raise ApiException(422, "VALIDATION_ERROR", "入力内容を確認してください", [
                    {"field": "tags", "message": f"タグは1家庭{TAGS_PER_HOUSEHOLD}個までです"},
                ])
            for name in new_names:
                tag_ids[name] = self.db.scalar(
                    insert(StockTag).values(household_id=household_id, name=name).returning(StockTag.id)
                )
        self.db.execute(delete(StockItemTag).where(StockItemTag.stock_item_id == stock_id))
        if names:
            self.db.execute(insert(StockItemTag), [
                {"stock_item_id": stock_id, "tag_id": tag_ids[name]} for name in names
            ])

    @staticmethod
    def _to_response(row, tags: list[str]) -> StockResponse:
        item, major_code, minor_code, unit_code, location_code = row
        return StockResponse(
            id=str(item.id), version=item.version, name=item.name,
            input_method=item.input_method,
            template_id=str(item.item_template_id) if item.item_template_id is not None else None,
            quantity_type=item.quantity_type, quantity=item.quantity, unit_code=unit_code,
            remaining_level=item.remaining_level, content_amount=item.content_amount,
            content_unit=item.content_unit, expires_on=item.expires_on,
            expiry_precision=item.expiry_precision, expiry_type=item.expiry_type,
            category_major_code=major_code, category_major_custom=item.category_major_custom,
            category_minor_code=minor_code, storage_location_code=location_code,
            tags=tags,
        )

    def list_stocks(self, household_id: int) -> list[StockResponse]:
        statement = (
            self._select_stock()
            .where(StockItem.household_id == household_id)
            .order_by(StockItem.expires_on.asc().nulls_last(), StockItem.id)
        )
        rows = self.db.execute(statement).all()
        tags = self._tag_names([row[0].id for row in rows])
        return [self._to_response(row, tags.get(row[0].id, [])) for row in rows]

    @staticmethod
    def _database_id(stock_id: str) -> int | None:
        # Oversized numeric IDs cannot exist in a bigint column. Avoid sending
        # them to the driver (or converting an unbounded integer string).
        significant = stock_id.lstrip("0") or "0"
        if len(significant) > 19 or int(significant) > 9223372036854775807:
            return None
        return int(significant)

    def get_stock(self, household_id: int, stock_id: str) -> StockResponse | None:
        database_id = self._database_id(stock_id)
        if database_id is None:
            return None
        row = self.db.execute(self._select_stock().where(
            StockItem.household_id == household_id, StockItem.id == database_id,
        )).first()
        if row is None:
            return None
        return self._to_response(row, self._tag_names([row[0].id]).get(row[0].id, []))

    def patch(self, household_id: int, stock_id: str, request: StockPatchRequest) -> StockResponse:
        try:
            current = self.get_stock(household_id, stock_id)
            if current is None:
                raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")
            if current.version != request.expected_version:
                raise ApiException(409, "STOCK_CONFLICT", "在庫が更新されています。再取得して確認してください")

            try:
                validated = StockPatchRequest.model_validate(
                    request.model_dump(exclude_unset=True), context={"current_stock": current},
                )
                changes = validated.model_dump(exclude_unset=True, exclude={"expected_version"})
                candidate = current.model_dump()
                if "quantity_type" in changes and changes["quantity_type"] != current.quantity_type:
                    inactive = ("remaining_level",) if changes["quantity_type"] == "count" else ("quantity", "unit_code")
                    candidate.update(dict.fromkeys(inactive))
                candidate.update(changes)
                merged = StockResponse.model_validate(candidate)
            except ValidationError as exc:
                # Use the existing common 422 handler, including its unchanged
                # handling of model-wide errors (details.field is still TBD).
                raise RequestValidationError([
                    {**error, "loc": ("body", *error["loc"])} for error in exc.errors()
                ]) from exc

            category = self._master(Category, merged.category_major_code, "category_major_code")
            minor = self._master(Subcategory, merged.category_minor_code, "category_minor_code")
            unit = self._master(Unit, merged.unit_code, "unit_code")
            location = self._master(StorageLocation, merged.storage_location_code, "storage_location_code")
            if minor is not None and minor.category_id != category.id:
                raise ApiException(422, "VALIDATION_ERROR", "入力内容を確認してください", [
                    {"field": "category_minor_code", "message": "選択した大分類に属する小分類を指定してください"},
                ])

            # 順番だけちがうタグは「変えていない」とみなす(有料の判定も、書きこみもしない)
            tags_changed = set(merged.tags) != set(current.tags)
            if tags_changed:
                self._require_paid_features(household_id)

            # Persist the validated full state, including explicit nulls and
            # inactive fields cleared by a count/bulk transition.
            values = merged.model_dump(exclude={
                "id", "version", "category_major_code", "category_minor_code", "unit_code", "storage_location_code",
                # Origin is immutable via PATCH. Do not write a stale FK back if
                # the template was deleted after reading the current snapshot.
                "input_method", "template_id",
                # Tags live in stock_item_tags and are written below.
                "tags",
            })
            if merged.content_amount is not None:
                values["content_amount"] = Decimal(str(merged.content_amount))
            values.update(category_id=category.id, subcategory_id=minor.id if minor else None,
                          unit_id=unit.id if unit else None, storage_location_id=location.id if location else None)
            changed_id = self.db.scalar(
                update(StockItem).where(
                    StockItem.id == int(current.id), StockItem.household_id == household_id,
                    StockItem.version == request.expected_version,
                ).values(**values, version=StockItem.version + 1)
                .returning(StockItem.id).execution_options(synchronize_session=False)
            )
            if changed_id is not None and tags_changed:
                self._replace_tags(household_id, changed_id, merged.tags)
            # Refresh any ORM identity-map snapshot before checking the result.
            self.db.expire_all()
            result = self.get_stock(household_id, stock_id)
            if result is None:
                raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")
            if changed_id is None:
                raise ApiException(409, "STOCK_CONFLICT", "在庫が更新されています。再取得して確認してください")
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise

    def list_tags(self, household_id: int) -> list[StockTagResponse]:
        """家庭のタグと、付いている在庫の数(0件のタグも出す)。順番は stock_tags.id の順。"""
        stock_count = func.count(StockItemTag.stock_item_id)
        rows = self.db.execute(
            select(StockTag.id, StockTag.name, stock_count)
            .outerjoin(StockItemTag, StockItemTag.tag_id == StockTag.id)
            .where(StockTag.household_id == household_id)
            .group_by(StockTag.id, StockTag.name)
            .order_by(StockTag.id)
        )
        return [StockTagResponse(id=str(tag_id), name=name, stock_count=count) for tag_id, name, count in rows]

    def delete(self, household_id: int, stock_id: str) -> None:
        try:
            database_id = self._database_id(stock_id)
            if database_id is None:
                raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")
            deleted_id = self.db.scalar(delete(StockItem).where(
                StockItem.id == database_id, StockItem.household_id == household_id,
            ).returning(StockItem.id))
            if deleted_id is None:
                raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
