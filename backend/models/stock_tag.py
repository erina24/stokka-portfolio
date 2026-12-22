"""在庫の #タグ(DB設計 4-5b・4-5c・v0.7)。

体調別の目じるし(FR-015)を、在庫に自由なタグ(例 #体調不良 #子どもの風邪用 #キャンプ)を付ける形にした。
stock_tags(家庭ごとのタグ。一度使ったタグは候補に出す)・stock_item_tags(在庫とタグのつながり)。
タグは食事提案・期限の表示には使わない(しぼりこみの目じるしだけ)。
"""

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin


class StockTag(TimestampMixin, Base):
    """家庭ごとのタグ(4-5b)。name は「#」を付けずに入れる。

    同じ家庭に同じ名前は1つだけ。在庫が全部消えても、タグは候補として残す。
    1つの在庫に付けられる数・1家庭のタグの数の上限は API で確かめる。
    """

    __tablename__ = "stock_tags"
    __table_args__ = (
        # 空・前後の空白はだめ(API で前後の空白を取ってから入れる)
        CheckConstraint("name <> '' AND name = btrim(name)", name="name_trimmed"),
        # 「#」は画面で付けるので、DB には入れない(全角の「＃」も)
        CheckConstraint("left(name, 1) NOT IN ('#', '＃')", name="name_without_hash"),
        UniqueConstraint("household_id", "name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # 家庭を消したらタグも消える。UNIQUE の先頭なので、household_id だけのインデックスはいらない
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(20), nullable=False)

    household: Mapped["Household"] = relationship(back_populates="stock_tags")  # noqa: F821
    # タグが付いている在庫(タグでしぼるとき)
    stock_items: Mapped[list["StockItem"]] = relationship(  # noqa: F821
        secondary="stock_item_tags", back_populates="tags", passive_deletes=True
    )


class StockItemTag(TimestampMixin, Base):
    """在庫とタグのつながり(4-5c)。在庫を消しても、タグを消しても、この行だけが消える。

    在庫とタグが同じ家庭かどうかは API で確かめる(表をまたぐので CHECK にはできない)。
    """

    __tablename__ = "stock_item_tags"

    stock_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stock_items.id", ondelete="CASCADE"), primary_key=True
    )
    # 主キーの2番目なので、インデックスを別に作る(タグでしぼる・タグを消すとき)
    tag_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stock_tags.id", ondelete="CASCADE"), primary_key=True, index=True
    )
