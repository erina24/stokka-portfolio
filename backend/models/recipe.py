"""レシピまわりの表(DB設計 4-11・4-12・4-12a・4-12b・4-12c)。

recipes(レシピ)・recipe_ingredients(材料)・food_tags(食べ物のタグ・マスター)・
recipe_tags(レシピのタグ)・recipe_alternatives(代わりのレシピ)。
中身(レシピ・タグのデータ)はひとみさんが用意する(#33)。ここでは表だけ作る。
"""

from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin

# AI 検証(experiments/recipe-agent)と同じ値(DB設計 4-11)。「電子レンジ」は v0.8(0012・ひとみさん #118)
COOKING_METHODS = ("非加熱", "湯せん", "湯沸かし・茹でる・煮る", "炒める", "電子レンジ")
FOOD_TAG_KINDS = ("ingredient", "flavor", "other")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class FoodTag(TimestampMixin, Base):
    """食べ物のタグ(4-12a)。苦手な物の候補とレシピのタグで同じ一覧を使う(GET /v1/food-tags)。

    kind:ingredient=食材/flavor=味付け/other=デザートなど(苦手な物の候補には出さない)。
    ほかのマスターとちがい、code が主キー(DB設計のとおり。recipe_tags などは code でつなぐ)。
    """

    __tablename__ = "food_tags"
    __table_args__ = (
        CheckConstraint(_in_list("kind", FOOD_TAG_KINDS), name="kind"),
        # グループに入れるのは食材だけ(v0.4)
        CheckConstraint("group_code IS NULL OR kind = 'ingredient'", name="group_only_for_ingredient"),
    )

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # 苦手な物の画面で、どのグループの中に出すか(v0.4・#32)。NULL=グループなし
    group_code: Mapped[str | None] = mapped_column(
        String(30), ForeignKey("food_tag_groups.code", ondelete="RESTRICT"), index=True
    )
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))


class FoodTagGroup(TimestampMixin, Base):
    """苦手な物の候補のグループ(4-12d・v0.4)。例:野菜・きのこ。画面で開いて選ぶ単位。

    家族の苦手な物(member_dislikes.group_code)も、このグループを見る(家族の表を作るときに足す)。
    """

    __tablename__ = "food_tag_groups"

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))


class Recipe(TimestampMixin, Base):
    """レシピ(4-11)。id は AI が返すレシピ番号(プログラムで存在を確かめる)。

    code はデータを入れる人が付ける英語の名前(例:saba_curry)。seed を入れ直しても同じレシピを指せるようにする。
    """

    __tablename__ = "recipes"
    __table_args__ = (
        CheckConstraint(_in_list("cooking_method", COOKING_METHODS), name="cooking_method"),
        CheckConstraint("servings > 0", name="servings_positive"),
        CheckConstraint("cook_minutes >= 0", name="cook_minutes_not_negative"),
        CheckConstraint("cooking_water_ml >= 0", name="cooking_water_ml_not_negative"),
        # 調理の水を使わないレシピは、水の量も 0(3日分の水の計算がずれないように)
        CheckConstraint(
            "uses_cooking_water OR cooking_water_ml = 0", name="cooking_water_consistent"
        ),
        CheckConstraint("jsonb_typeof(steps) = 'array'", name="steps_is_array"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    # 何人分(大人1人=1)。材料の量と調理の水の量は、この人数分の量
    servings: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    cook_minutes: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # 手順の文の配列(例:["お湯をわかす", "…"])
    steps: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # 列は残して、MVP では空のまま使わない(v0.2.5 11/19 決定⑨)
    meal_slots: Mapped[str | None] = mapped_column(String(30))
    can_be_main_meal: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    cooking_method: Mapped[str] = mapped_column(String(20), nullable=False)
    uses_fire: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # 「火を使わない」には入れない(11/12 決定)
    uses_microwave: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    uses_cooking_water: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # servings 人分の量(ml)
    cooking_water_ml: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    has_staple: Mapped[bool] = mapped_column(Boolean, nullable=False)
    has_protein: Mapped[bool] = mapped_column(Boolean, nullable=False)
    has_vegetable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # 注意書き(例:「温めずに食べられる商品だけ」)。#33 の JSON の note。NULL=なし(v0.4)
    note: Mapped[str | None] = mapped_column(Text)

    # レシピを消したら材料・タグ・代わりのレシピも消える。DB の ON DELETE CASCADE とそろえる
    ingredients: Mapped[list["RecipeIngredient"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RecipeIngredient.id",
    )
    tags: Mapped[list["RecipeTag"]] = relationship(
        back_populates="recipe", cascade="all, delete-orphan", passive_deletes=True
    )
    alternatives: Mapped[list["RecipeAlternative"]] = relationship(
        back_populates="recipe",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="RecipeAlternative.recipe_id",
    )


class RecipeIngredient(TimestampMixin, Base):
    """レシピの材料(4-12)。在庫と合わせるのは小分類だけ(11/16 ゆりの案)。"""

    __tablename__ = "recipe_ingredients"
    __table_args__ = (
        # 在庫から使う材料には、かならず小分類を入れる(大分類だけでは合わせない)
        CheckConstraint(
            "from_stock = false OR subcategory_id IS NOT NULL", name="from_stock_needs_subcategory"
        ),
        CheckConstraint("amount IS NULL OR amount > 0", name="amount_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    recipe_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 画面に出す材料名(例:さば缶・にんじん)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    # true=在庫から使う/false=追加で用意する食材
    from_stock: Mapped[bool] = mapped_column(Boolean, nullable=False)
    category_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("categories.id", ondelete="RESTRICT"), index=True
    )
    subcategory_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("subcategories.id", ondelete="RESTRICT"), index=True
    )
    # recipes.servings 人分の量
    amount: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    # 在庫の単位と同じなら「作った」で自動で減らす
    unit_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("units.id", ondelete="RESTRICT"), index=True
    )

    recipe: Mapped["Recipe"] = relationship(back_populates="ingredients")


class RecipeTag(TimestampMixin, Base):
    """レシピのタグ(4-12b)。苦手な物(tag_code)とコードどうしでくらべる。"""

    __tablename__ = "recipe_tags"

    # 主キーは (recipe_id, tag_code)。recipe_id は主キーの先頭なのでインデックスはいらない
    recipe_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True
    )
    tag_code: Mapped[str] = mapped_column(
        String(30), ForeignKey("food_tags.code", ondelete="RESTRICT"), primary_key=True, index=True
    )

    recipe: Mapped["Recipe"] = relationship(back_populates="tags")


class RecipeAlternative(TimestampMixin, Base):
    """代わりのレシピ(4-12c)。例:カレーが苦手 → わかめ飯とツナ。"""

    __tablename__ = "recipe_alternatives"
    __table_args__ = (
        CheckConstraint("recipe_id <> alternative_recipe_id", name="not_self"),
    )

    # 主キーは (recipe_id, alternative_recipe_id)
    recipe_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True
    )
    # 代わりのレシピを消したら、この行も消える
    alternative_recipe_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    # どのタグが苦手なときの代わりか(例:curry)
    dislike_tag_code: Mapped[str | None] = mapped_column(
        String(30), ForeignKey("food_tags.code", ondelete="RESTRICT"), index=True
    )

    recipe: Mapped["Recipe"] = relationship(back_populates="alternatives", foreign_keys=[recipe_id])
    alternative_recipe: Mapped["Recipe"] = relationship(foreign_keys=[alternative_recipe_id])
