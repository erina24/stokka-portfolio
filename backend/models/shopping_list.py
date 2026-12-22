"""買い物リスト(DB設計 4-18)。

計算は API(FastAPI)で行い、結果をここに保存する。利用者が「再計算」したら、同じ家庭・日数の行を上書きする。
1人1日の量は stockpile_groups、年齢の換算は age_groups に持つ(数字はコードに書かない)。
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin


class ShoppingList(TimestampMixin, Base):
    """家庭・日数(3日/7日)ごとに最新の1つ。お試しが終わったあとも消さない(見るだけにするのは API)。"""

    __tablename__ = "shopping_lists"
    __table_args__ = (
        CheckConstraint("days IN (3, 7)", name="days"),
        CheckConstraint("member_count >= 0", name="member_count_not_negative"),
        CheckConstraint("total_portion >= 0", name="total_portion_not_negative"),
        # household_id が先頭なので、household_id だけのインデックスは作らない(5章)
        UniqueConstraint("household_id", "days"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    days: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # 計算したときの家族の人数(実人数)と、ごはんの人数(age_groups.portion の合計)。家族が変わったか見るため
    member_count: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    total_portion: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False)
    # 計算した日時(画面に「〇月〇日 〇時に計算」と出す)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    household: Mapped["Household"] = relationship(back_populates="shopping_lists")  # noqa: F821
    items: Mapped[list["ShoppingListItem"]] = relationship(
        back_populates="shopping_list",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ShoppingListItem.stockpile_group_code",
    )
    # 小分類が入っていない在庫(分類の確認が必要な在庫)。再表示のときも、どの在庫かを出す(v0.8)
    unclassified_stocks: Mapped[list["ShoppingListUnclassifiedStock"]] = relationship(
        back_populates="shopping_list",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ShoppingListUnclassifiedStock.stock_item_id",
    )


class ShoppingListItem(TimestampMixin, Base):
    """グループごとの計算の結果。量は整数(水は ml、ごはんは食・回)。水は大きくなるので bigint。

    在庫がわからない(中身の量が入っていない など)ときは stock_amount・shortage_amount を NULL にし(0 にしない)、
    stock_unknown_reasons にわからない理由を1つ以上入れる(理由のコードは API で決める。v0.8 で複数にした)。
    """

    __tablename__ = "shopping_list_items"
    __table_args__ = (
        CheckConstraint("amount_unit IN ('ml', 'meal', 'times')", name="amount_unit"),
        CheckConstraint("required_amount >= 0", name="required_amount_not_negative"),
        CheckConstraint("stock_amount IS NULL OR stock_amount >= 0", name="stock_amount_not_negative"),
        CheckConstraint(
            "shortage_amount IS NULL OR shortage_amount >= 0", name="shortage_amount_not_negative"
        ),
        CheckConstraint(
            "stock_amount IS NOT NULL OR shortage_amount IS NULL",
            name="unknown_stock_means_unknown_shortage",
        ),
        CheckConstraint(
            "(stock_amount IS NULL) = (cardinality(stock_unknown_reasons) > 0)", name="unknown_reasons_pair"
        ),
        CheckConstraint(
            "array_position(stock_unknown_reasons, NULL) IS NULL AND array_position(stock_unknown_reasons, '') IS NULL",
            name="unknown_reasons_not_empty",
        ),
    )

    shopping_list_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shopping_lists.id", ondelete="CASCADE"), primary_key=True
    )
    stockpile_group_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("stockpile_groups.code", ondelete="RESTRICT"), primary_key=True, index=True
    )
    # 計算したときの単位(あとでグループの単位が変わっても、保存した結果の意味が変わらないように)
    amount_unit: Mapped[str] = mapped_column(String(10), nullable=False)
    # 水(ml)は integer をこえることがあるので bigint
    required_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stock_amount: Mapped[int | None] = mapped_column(BigInteger)
    shortage_amount: Mapped[int | None] = mapped_column(BigInteger)
    # 在庫がわからない理由(例:大袋で残りの量がわからない・中身の量が入っていない)。1つのグループに複数入る。
    # わかるときは空の配列 []。同じ理由は API で1つにまとめてから入れる(v0.8・ゆりさん #84)
    stock_unknown_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), nullable=False, server_default=text("'{}'")
    )

    shopping_list: Mapped[ShoppingList] = relationship(back_populates="items")


class ShoppingListUnclassifiedStock(TimestampMixin, Base):
    """小分類が入っていない在庫(どのグループにも数えられない在庫)。計算したときに API が入れる(v0.8・ゆりさん #123)。

    在庫を消したら、この行も消える(消えた在庫は出さない)。在庫とリストが同じ家庭かは API で確かめる。
    """

    __tablename__ = "shopping_list_unclassified_stocks"

    shopping_list_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shopping_lists.id", ondelete="CASCADE"), primary_key=True
    )
    stock_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stock_items.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    shopping_list: Mapped[ShoppingList] = relationship(back_populates="unclassified_stocks")
