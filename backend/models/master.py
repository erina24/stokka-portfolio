"""在庫で使うマスター(DB設計 4-6〜4-10・4-10c・4-10e)。

categories(大分類)・subcategories(小分類)・units(単位)・storage_locations(保管場所)・
item_templates(ひな形)・age_groups(年齢区分)・stockpile_groups(備蓄のめやすのグループ)。
API では id ではなく code でやりとりする(DB設計 4-5)。
"""

from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Numeric,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


def sort_order_column() -> Mapped[int]:
    return mapped_column(SmallInteger, nullable=False, server_default=text("0"))


class Category(TimestampMixin, Base):
    """大分類(4-6)。例:staple=主食。other=そのほか(手入力は stock_items.category_major_custom)。"""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    sort_order: Mapped[int] = sort_order_column()


class Subcategory(TimestampMixin, Base):
    """小分類(4-7)。AI はこの一覧の中から選ぶ。レシピの材料と在庫は小分類が同じときだけ照らし合わせる。"""

    __tablename__ = "subcategories"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # マスターへの外部キーは RESTRICT(使われている分類は消せない)。外部キーにはインデックス(5章)
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(30), nullable=False)
    sort_order: Mapped[int] = sort_order_column()
    # 買い物リストでどのグループに数えるか(v0.4)。NULL=どこにも数えない(ルゥ・お茶・ミルクなど)
    stockpile_group_code: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("stockpile_groups.code", ondelete="RESTRICT"), index=True
    )


class Unit(TimestampMixin, Base):
    """単位(4-8)。数で管理する在庫(count)の単位。例:can=缶。"""

    __tablename__ = "units"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(10), nullable=False)
    sort_order: Mapped[int] = sort_order_column()


class StorageLocation(TimestampMixin, Base):
    """保管場所(4-9)。MVP はみんな同じ選択肢。在庫に入れなくてもよい(NULL=未登録)。"""

    __tablename__ = "storage_locations"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    sort_order: Mapped[int] = sort_order_column()


class ItemTemplate(TimestampMixin, Base):
    """ひな形(4-10)。選ぶと商品名・分類・単位・中身の量が入るだけ(自動で在庫にはしない)。

    中身(どの食品を入れるか)はひとみさんが用意する。
    """

    __tablename__ = "item_templates"
    __table_args__ = (
        CheckConstraint("quantity_type IN ('count', 'bulk')", name="quantity_type"),
        CheckConstraint(
            "content_amount IS NULL OR content_amount > 0", name="content_amount_positive"
        ),
        CheckConstraint(
            "content_unit IS NULL OR content_unit IN ('g', 'ml')", name="content_unit"
        ),
        CheckConstraint(
            "(content_amount IS NULL) = (content_unit IS NULL)", name="content_pair"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # seed で見分けるコード(名前は変わることがあるので)。UNIQUE。seed の行には必ず入れる(0009)
    code: Mapped[str | None] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    subcategory_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("subcategories.id", ondelete="RESTRICT"), index=True
    )
    quantity_type: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'count'")
    )
    content_amount: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    content_unit: Mapped[str | None] = mapped_column(String(10))
    unit_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("units.id", ondelete="RESTRICT"), index=True
    )
    # 「おすすめ」の印(在庫0で登録する画面で、最初から ✓ を付けておく)。どれをおすすめにするかはひとみさんのデータ(#33)
    is_recommended: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    sort_order: Mapped[int] = sort_order_column()


class AgeGroup(TimestampMixin, Base):
    """年齢区分と人数の換算(4-10c)。portion=ごはんを何人分として数えるか(大人1.0・子ども0.8・0〜2歳0)。

    家族の表(family_members)はこの code を見る。水は portion を使わず、家族の実人数で数える(11/16 決定)。
    """

    __tablename__ = "age_groups"
    __table_args__ = (CheckConstraint("portion >= 0", name="portion_not_negative"),)

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    portion: Mapped[Decimal] = mapped_column(Numeric(3, 1), nullable=False)
    sort_order: Mapped[int] = sort_order_column()


class StockpileGroup(TimestampMixin, Base):
    """備蓄のめやすのグループ(4-10e)。1人1日にどれだけいるか(仮の基準 v0.1)。

    数字はコードに書かず、この表に持つ。基準が変わったら UPDATE するだけ。
    uses_age_portion=false(水)は、年齢の換算を使わず家族の実人数で数える。
    """

    __tablename__ = "stockpile_groups"
    __table_args__ = (
        CheckConstraint("daily_amount > 0", name="daily_amount_positive"),
        CheckConstraint("amount_unit IN ('ml', 'meal', 'times')", name="amount_unit"),
    )

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    daily_amount: Mapped[Decimal] = mapped_column(Numeric(6, 1), nullable=False)
    amount_unit: Mapped[str] = mapped_column(String(10), nullable=False)
    uses_age_portion: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    sort_order: Mapped[int] = sort_order_column()
