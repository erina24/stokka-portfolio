"""Read shared template defaults using existing models, without writes or seeds.

Authentication belongs to the router; shared masters need no household lookup.
Query/validation failures propagate for the existing common 500 handler;
they never become invented data or a successful empty list.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Category, ItemTemplate, StockpileGroup, Subcategory, Unit
from schemas.stock_templates import StockTemplateListResponse, StockTemplateResponse


class StockTemplatesService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_templates(self) -> StockTemplateListResponse:
        statement = (
            select(ItemTemplate, Category.code, Subcategory.code, Subcategory.category_id, Unit.code,
                   StockpileGroup.code, StockpileGroup.name)
            .join(Category, ItemTemplate.category_id == Category.id)
            .outerjoin(Subcategory, ItemTemplate.subcategory_id == Subcategory.id)
            .outerjoin(StockpileGroup, Subcategory.stockpile_group_code == StockpileGroup.code)
            .outerjoin(Unit, ItemTemplate.unit_id == Unit.id)
            .order_by(ItemTemplate.sort_order, ItemTemplate.id)
        )
        items = []
        for template, major_code, minor_code, minor_parent_id, unit_code, group_code, group_name in self.db.execute(statement):
            if minor_parent_id is not None and minor_parent_id != template.category_id:
                raise ValueError("Template subcategory does not belong to its category")
            items.append(StockTemplateResponse(
                template_id=str(template.id), name=template.name,
                category_major_code=major_code, category_minor_code=minor_code, unit_code=unit_code,
                stockpile_group_code=group_code, stockpile_group_name=group_name,
                quantity_type=template.quantity_type, is_recommended=template.is_recommended,
                content_amount=template.content_amount, content_unit=template.content_unit,
            ))
        return StockTemplateListResponse(items=items)
