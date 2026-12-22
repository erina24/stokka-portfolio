"""stock_items(在庫)DB設計 4-5。"""

from datetime import date
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin


class StockItem(TimestampMixin, Base):
    __tablename__ = "stock_items"
    __table_args__ = (
        # 数で管理(count)と大袋(bulk)のどちらか一方だけ。大袋のときは unit_id も NULL(v0.2.5)
        CheckConstraint(
            "(quantity_type = 'count' AND quantity IS NOT NULL AND unit_id IS NOT NULL"
            " AND remaining_level IS NULL)"
            " OR (quantity_type = 'bulk' AND remaining_level IS NOT NULL AND quantity IS NULL"
            " AND unit_id IS NULL)",
            name="quantity_type_fields",
        ),
        CheckConstraint("quantity IS NULL OR quantity BETWEEN 0 AND 999", name="quantity_range"),
        # 「なくなった(empty)」は使ったあとだけ。登録で受け付けないのは API で確かめる
        CheckConstraint(
            "remaining_level IS NULL OR remaining_level IN ('full', 'half', 'low', 'empty')",
            name="remaining_level",
        ),
        CheckConstraint(
            "content_amount IS NULL OR content_amount > 0", name="content_amount_positive"
        ),
        CheckConstraint(
            "content_unit IS NULL OR content_unit IN ('g', 'ml')", name="content_unit"
        ),
        # 中身の量と単位は2つセット(PR #31 のスキーマと同じ)
        CheckConstraint(
            "(content_amount IS NULL) = (content_unit IS NULL)", name="content_pair"
        ),
        CheckConstraint("expiry_precision IN ('day', 'month')", name="expiry_precision"),
        # 期限は、数量が 0・大袋が「なくなった」のときだけ空にできる(v0.4)。0 になっても入っている期限は消さない
        CheckConstraint("(expires_on IS NULL) = (expiry_precision IS NULL)", name="expiry_pair"),
        CheckConstraint("expiry_type IS NULL OR expires_on IS NOT NULL", name="expiry_type_needs_date"),
        CheckConstraint(
            "expires_on IS NOT NULL OR COALESCE(quantity = 0, false) OR COALESCE(remaining_level = 'empty', false)",
            name="expiry_required_when_in_stock",
        ),
        CheckConstraint(
            "expiry_type IS NULL OR expiry_type IN ('best_before', 'use_by', 'estimated')",
            name="expiry_type",
        ),
        CheckConstraint(
            "input_method IN ('manual', 'template', 'photo')", name="input_method"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        # 在庫一覧の「期限が近い順」と、提案の「1か月以内」に使う
        Index("ix_stock_items_household_id_expires_on", "household_id", "expires_on"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # 家庭のデータは家庭を消すと一緒に消える。(household_id, expires_on) のインデックスが先頭なので、単独のインデックスは作らない
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # 大分類が「そのほか」(other)で手入力したときだけ入れる(API でチェック)
    category_major_custom: Mapped[str | None] = mapped_column(String(20))
    subcategory_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("subcategories.id", ondelete="RESTRICT"), index=True
    )
    quantity_type: Mapped[str] = mapped_column(String(10), nullable=False)
    quantity: Mapped[int | None] = mapped_column(Integer)
    unit_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("units.id", ondelete="RESTRICT"), index=True
    )
    remaining_level: Mapped[str | None] = mapped_column(String(10))
    content_amount: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    content_unit: Mapped[str | None] = mapped_column(String(10))
    # 年・月だけのときは、その月の最後の日を入れる。NULL=期限なし(数量 0 で登録したときだけ)
    expires_on: Mapped[date | None] = mapped_column(Date)
    expiry_precision: Mapped[str | None] = mapped_column(String(10), server_default=text("'day'"))
    expiry_type: Mapped[str | None] = mapped_column(
        String(20), server_default=text("'best_before'")
    )
    # NULL=在庫一覧で「未登録」
    storage_location_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("storage_locations.id", ondelete="RESTRICT"), index=True
    )
    # ひな形を消しても在庫は残す
    item_template_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("item_templates.id", ondelete="SET NULL"), index=True
    )
    input_method: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'manual'")
    )
    # 直すたびに1ふえる。同時に直したときの上書きを防ぐ(API の version・409)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))

    household: Mapped["Household"] = relationship(back_populates="stock_items")  # noqa: F821
    # #タグ(v0.7)。在庫を消すと、つながり(stock_item_tags)だけ消える。タグは候補として残る
    tags: Mapped[list["StockTag"]] = relationship(  # noqa: F821
        secondary="stock_item_tags",
        back_populates="stock_items",
        passive_deletes=True,
        order_by="StockTag.name",
    )
