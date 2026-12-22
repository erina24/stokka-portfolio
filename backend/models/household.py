"""households(家庭)DB設計 4-1。"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    SmallInteger,
    String,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin


class Household(TimestampMixin, Base):
    __tablename__ = "households"
    __table_args__ = (
        CheckConstraint(
            "cooking_time_minutes IS NULL OR cooking_time_minutes IN (10, 20, 30)",
            name="cooking_time_minutes",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # 調理時間の上限(10/20/30 分)。NULL=まだ家族の条件を入れていない
    cooking_time_minutes: Mapped[int | None] = mapped_column(SmallInteger)
    # マスターへの外部キーは RESTRICT(使われているプランは消せない)。外部キーにはインデックス(講師の指摘③)
    plan_code: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("plans.code", ondelete="RESTRICT"),
        nullable=False,
        server_default=text("'free'"),
        index=True,
    )
    # お試し(1週間)が始まった日時 = 登録した日時
    trial_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # お試しのポップアップを出した日時。NULL=まだ出していない
    trial_notice_shown_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255))
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255))
    # 有料プランが使える最後の日時(解約しても、この日時までは使える)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 解約が決まっている(期限の日に終わる)か。プランの画面の「〇月〇日まで使えます」に使う(0016・#40)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())

    # 家庭を消したら users も消す。DB の ON DELETE CASCADE とそろえる
    # (users を読みこんだあとに session.delete(household) しても、household_id を NULL にしない)
    users: Mapped[list["User"]] = relationship(  # noqa: F821
        back_populates="household", cascade="all, delete-orphan", passive_deletes=True
    )
    # 在庫も同じ(家庭を消したら在庫も消える)
    stock_items: Mapped[list["StockItem"]] = relationship(  # noqa: F821
        back_populates="household", cascade="all, delete-orphan", passive_deletes=True
    )
    # 在庫の #タグも同じ(v0.7)
    stock_tags: Mapped[list["StockTag"]] = relationship(  # noqa: F821
        back_populates="household",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="StockTag.name",
    )
    # 家族も同じ(v0.6)
    family_members: Mapped[list["FamilyMember"]] = relationship(  # noqa: F821
        back_populates="household",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="FamilyMember.sort_order, FamilyMember.id",
    )
    # 買い物リストも同じ
    shopping_lists: Mapped[list["ShoppingList"]] = relationship(  # noqa: F821
        back_populates="household", cascade="all, delete-orphan", passive_deletes=True
    )
