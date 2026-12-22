"""plans(プラン・マスター)DB設計 4-10b。"""

from sqlalchemy import ARRAY, CheckConstraint, Integer, SmallInteger, String, text
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class Plan(TimestampMixin, Base):
    __tablename__ = "plans"
    __table_args__ = (CheckConstraint("monthly_price_yen >= 0", name="monthly_price_yen_not_negative"),)

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    # 1か月の写真の読み取り回数(11/18 からファミリーにも上限)
    monthly_photo_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    # 1か月のレシピ提案の回数(11/18 夜 ひとみ:無料30・ライト60・ファミリー90)
    monthly_recipe_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    # のこり回数のお知らせを出す回数(大きい順)。3・1回はポップアップ、それより上は小さく表示
    photo_notice_thresholds: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger), nullable=False, server_default=text("'{}'")
    )
    recipe_notice_thresholds: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger), nullable=False, server_default=text("'{}'")
    )
    # 画面に出す月の値段(円)。値段を変えるときは、Stripe で新しい値段を作り、この行の2つを UPDATE する(v0.4)
    monthly_price_yen: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # Stripe の月払いの値段の ID(price_...)。無料は NULL。テストと本番で値がちがうので、マイグレーションには入れない
    stripe_price_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    sort_order: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
