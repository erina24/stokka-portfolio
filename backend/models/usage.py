"""利用回数の記録(DB設計 4-2b・4-2c・4-2d)。

photo_scans(写真の読み取り)・suggestion_uses(レシピ提案)は、処理の前に reserved で枠をとり、
返せたら completed にする。今月の回数は completed の行の数(日本時間の毎月1日にもどる)。
1か月の上限は plans(monthly_photo_limit・monthly_recipe_limit)に持つ。数字はコードに書かない。
"""

from datetime import datetime

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin

RESERVATION_STATUSES = ("reserved", "completed")
SUGGESTION_KINDS = ("today", "three_days")


def _reservation_checks() -> tuple[CheckConstraint, CheckConstraint]:
    return (
        CheckConstraint("status IN ('reserved', 'completed')", name="status"),
        # 確定した行だけ確定の日時がある
        CheckConstraint("(status = 'completed') = (completed_at IS NOT NULL)", name="completed_at_pair"),
    )


class PhotoScan(TimestampMixin, Base):
    """写真の読み取りの記録(4-2b)。写真そのものは保存しない。"""

    __tablename__ = "photo_scans"
    __table_args__ = (
        *_reservation_checks(),
        Index(None, "household_id", "scanned_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    # 月の回数に数えるか。お試しの1週間だけ false(お試しは1日の回数で数える)
    is_counted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    # 読み取りを始めた日時(=予約した日時)。どの月の1回かはこの日時(日本時間)で決める
    scanned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'reserved'"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SuggestionUse(TimestampMixin, Base):
    """レシピ提案の記録(4-2c)。提案1回で1行(作り直しもそのたびに1回・3日分もまとめて1回)。"""

    __tablename__ = "suggestion_uses"
    __table_args__ = (
        CheckConstraint("kind IN ('today', 'three_days')", name="kind"),
        *_reservation_checks(),
        Index(None, "household_id", "used_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    # today=今日のごはん/three_days=3日分。meal_plans.kind と同じ値
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'reserved'"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UsageNotice(TimestampMixin, Base):
    """のこり回数のポップアップを出した記録(4-2d)。同じ月・同じ回数は1回だけ。"""

    __tablename__ = "usage_notices"
    __table_args__ = (
        CheckConstraint("kind IN ('photo', 'recipe')", name="kind"),
        CheckConstraint("year_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="year_month_format"),
        CheckConstraint("remaining >= 0", name="remaining_not_negative"),
        # household_id が先頭なので、household_id だけのインデックスはいらない
        UniqueConstraint("household_id", "kind", "year_month", "remaining"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # どの月のお知らせか(日本時間。例 2026-11)
    year_month: Mapped[str] = mapped_column(CHAR(7), nullable=False)
    # ポップアップを出したときののこり回数(3 か 1)
    remaining: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    shown_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
