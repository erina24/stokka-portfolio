"""Read shared stock masters; authentication/household policy belongs to the router.

Reuse existing models and the caller's Session. No writes, fixed code lists,
fallback data or caches. DB exceptions propagate to the router's existing
common error handler; no household-initialization 404 is introduced here.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Category, StorageLocation, Subcategory, Unit
from schemas.stock_options import StockMinorCategoryOption, StockOption, StockOptionsResponse


class StockOptionsService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _options(self, model: type[Category] | type[Unit] | type[StorageLocation]) -> list[StockOption]:
        statement = select(model.code, model.name.label("label")).order_by(model.sort_order, model.id)
        return [StockOption.model_validate(row) for row in self.db.execute(statement).mappings()]

    def get_options(self) -> StockOptionsResponse:
        major_categories = self._options(Category)
        minor_statement = (
            select(Subcategory.code, Subcategory.name.label("label"), Category.code.label("major_code"))
            .join(Category, Subcategory.category_id == Category.id)
            .order_by(Subcategory.sort_order, Subcategory.id)
        )
        minor_categories = [
            StockMinorCategoryOption.model_validate(row)
            for row in self.db.execute(minor_statement).mappings()
        ]
        return StockOptionsResponse(
            major_categories=major_categories,
            minor_categories=minor_categories,
            units=self._options(Unit),
            storage_locations=self._options(StorageLocation),
        )
