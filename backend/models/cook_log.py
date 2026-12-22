"""「作った」の記録(DB設計 4-17)。

cook_logs(API の completion_id)・cook_log_items(そのとき減らした在庫と数)。
同じ idempotency_key でもう一度送られたら、在庫は減らさずにこの記録から1回目の返事を作る(API 7-6)。
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin

COOK_REASON_CODES = ("INSUFFICIENT_STOCK", "CALCULATION_UNKNOWN")


class CookLog(TimestampMixin, Base):
    __tablename__ = "cook_logs"
    __table_args__ = (
        CheckConstraint("status IN ('completed')", name="status"),
        CheckConstraint("servings > 0", name="servings_positive"),
        # 提案が残っているあいだは、2つの値は同じ
        CheckConstraint(
            "meal_plan_item_id IS NULL OR meal_plan_item_id = suggestion_id", name="suggestion_id_matches_item"
        ),
        # 同じキーで2回減らさない。household_id が先頭なので、household_id だけのインデックスはいらない
        UniqueConstraint("household_id", "idempotency_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    # どの提案から作ったか(JOIN 用)。提案が消えたら NULL になる(SET NULL)。記録は残す
    meal_plan_item_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("meal_plan_items.id", ondelete="SET NULL"), index=True
    )
    recipe_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # 何人分作ったか(提案の servings を写す。提案が消えても分かるように。v0.5)
    servings: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False)
    # 作ったときの suggestion_id(= meal_plan_item_id)。外部キーにしないので、提案が消えても残る。
    # 同じキーの再送では、この値から1回目と同じ suggestion_id を返す(PR #95 ゆり②)
    suggestion_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 1回の「作った」ごとのキーと、送られた内容のハッシュ(同じキーで内容がちがえば 409)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'completed'"))
    cooked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    items: Mapped[list["CookLogItem"]] = relationship(
        back_populates="cook_log",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CookLogItem.id",
    )


class CookLogItem(TimestampMixin, Base):
    """そのとき減らした在庫と数。今の在庫は見ずに、この「そのときの値」だけで1回目の返事を作る。"""

    __tablename__ = "cook_log_items"
    __table_args__ = (
        CheckConstraint(
            "requested_quantity IS NULL OR requested_quantity >= 0", name="requested_quantity_not_negative"
        ),
        CheckConstraint(
            "deducted_quantity IS NULL OR deducted_quantity >= 0", name="deducted_quantity_not_negative"
        ),
        CheckConstraint(
            "shortage_quantity IS NULL OR shortage_quantity >= 0", name="shortage_quantity_not_negative"
        ),
        CheckConstraint("quantity_after IS NULL OR quantity_after >= 0", name="quantity_after_not_negative"),
        CheckConstraint("version_after IS NULL OR version_after >= 1", name="version_after_positive"),
        # 減らしたかった数 = 実際に減らした数 + 足りなかった数(3つともわかるとき)
        CheckConstraint(
            "requested_quantity IS NULL OR deducted_quantity IS NULL OR shortage_quantity IS NULL"
            " OR requested_quantity = deducted_quantity + shortage_quantity",
            name="quantities_add_up",
        ),
        CheckConstraint(
            "remaining_level_after IS NULL OR remaining_level_after IN ('full', 'half', 'low', 'empty')",
            name="remaining_level_after",
        ),
        CheckConstraint(
            "reason_code IS NULL OR reason_code IN ('INSUFFICIENT_STOCK', 'CALCULATION_UNKNOWN')",
            name="reason_code",
        ),
        # 足りなかったときは、かならず理由を入れる
        CheckConstraint("COALESCE(shortage_quantity, 0) = 0 OR reason_code IS NOT NULL", name="shortage_needs_reason"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    cook_log_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cook_logs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 減らした在庫の ID。外部キーにしない(在庫を消しても ID を残す。11/16 決定)
    stock_item_id: Mapped[int | None] = mapped_column(BigInteger)
    requested_quantity: Mapped[int | None] = mapped_column(Integer)
    deducted_quantity: Mapped[int | None] = mapped_column(Integer)
    # 足りなかった個数(計算できないときは NULL。0 にしない)
    shortage_quantity: Mapped[int | None] = mapped_column(Integer)
    # 使ったあとの残量(大袋)
    remaining_level_after: Mapped[str | None] = mapped_column(String(10))
    # 減らしたあとの個数と version(API の updated_stocks)
    quantity_after: Mapped[int | None] = mapped_column(Integer)
    version_after: Mapped[int | None] = mapped_column(Integer)
    unit_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("units.id", ondelete="RESTRICT"), index=True
    )
    # 足りなかった理由(足りたときは NULL)
    reason_code: Mapped[str | None] = mapped_column(String(30))

    cook_log: Mapped[CookLog] = relationship(back_populates="items")
