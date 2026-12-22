"""レシピまわりの表を作る(DB設計 4-11・4-12・4-12a・4-12b・4-12c)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-28

food_tags・recipes・recipe_ingredients・recipe_tags・recipe_alternatives。
- 表だけ作る。レシピとタグの中身はひとみさんが用意する(#33。seed で入れる)
- recipes に code(英語の名前)を足す。seed を入れ直しても同じレシピを指せるように(11/28 タスク一覧)
- 調理の水の量・材料の量は recipes.servings 人分の量
- food_tags は苦手な物の候補とレシピのタグで共通(GET /v1/food-tags)。member_dislikes.tag_code の外部キーは、
  家族の条件の表を作るとき(#32)に足す
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def fk(table: str, column: str, ref: str, ondelete: str) -> sa.ForeignKeyConstraint:
    ref_table = ref.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column], [ref], name=op.f(f"fk_{table}_{column}_{ref_table}"), ondelete=ondelete
    )


def upgrade() -> None:
    op.create_table(
        "food_tags",
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("name", sa.String(20), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        sa.CheckConstraint("kind IN ('ingredient', 'flavor', 'other')", name=op.f("ck_food_tags_kind")),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_food_tags")),
    )

    op.create_table(
        "recipes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("servings", sa.SmallInteger(), nullable=False),
        sa.Column("cook_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("steps", postgresql.JSONB(), nullable=False),
        sa.Column("meal_slots", sa.String(30), nullable=True),
        sa.Column("can_be_main_meal", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("cooking_method", sa.String(20), nullable=False),
        sa.Column("uses_fire", sa.Boolean(), nullable=False),
        sa.Column("uses_microwave", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("uses_cooking_water", sa.Boolean(), nullable=False),
        sa.Column("cooking_water_ml", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("has_staple", sa.Boolean(), nullable=False),
        sa.Column("has_protein", sa.Boolean(), nullable=False),
        sa.Column("has_vegetable", sa.Boolean(), nullable=False),
        *timestamps(),
        sa.CheckConstraint(
            "cooking_method IN ('非加熱', '湯せん', '湯沸かし・茹でる・煮る', '炒める')",
            name=op.f("ck_recipes_cooking_method"),
        ),
        sa.CheckConstraint("servings > 0", name=op.f("ck_recipes_servings_positive")),
        sa.CheckConstraint("cook_minutes >= 0", name=op.f("ck_recipes_cook_minutes_not_negative")),
        sa.CheckConstraint("cooking_water_ml >= 0", name=op.f("ck_recipes_cooking_water_ml_not_negative")),
        sa.CheckConstraint(
            "uses_cooking_water OR cooking_water_ml = 0", name=op.f("ck_recipes_cooking_water_consistent")
        ),
        sa.CheckConstraint("jsonb_typeof(steps) = 'array'", name=op.f("ck_recipes_steps_is_array")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recipes")),
        sa.UniqueConstraint("code", name=op.f("uq_recipes_code")),
    )

    op.create_table(
        "recipe_ingredients",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("recipe_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("from_stock", sa.Boolean(), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.Column("subcategory_id", sa.BigInteger(), nullable=True),
        sa.Column("amount", sa.Numeric(6, 2), nullable=True),
        sa.Column("unit_id", sa.BigInteger(), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "from_stock = false OR subcategory_id IS NOT NULL",
            name=op.f("ck_recipe_ingredients_from_stock_needs_subcategory"),
        ),
        sa.CheckConstraint("amount IS NULL OR amount > 0", name=op.f("ck_recipe_ingredients_amount_positive")),
        fk("recipe_ingredients", "recipe_id", "recipes.id", "CASCADE"),
        fk("recipe_ingredients", "category_id", "categories.id", "RESTRICT"),
        fk("recipe_ingredients", "subcategory_id", "subcategories.id", "RESTRICT"),
        fk("recipe_ingredients", "unit_id", "units.id", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recipe_ingredients")),
    )
    for column in ("recipe_id", "category_id", "subcategory_id", "unit_id"):
        op.create_index(op.f(f"ix_recipe_ingredients_{column}"), "recipe_ingredients", [column])

    op.create_table(
        "recipe_tags",
        sa.Column("recipe_id", sa.BigInteger(), nullable=False),
        sa.Column("tag_code", sa.String(30), nullable=False),
        *timestamps(),
        fk("recipe_tags", "recipe_id", "recipes.id", "CASCADE"),
        fk("recipe_tags", "tag_code", "food_tags.code", "RESTRICT"),
        sa.PrimaryKeyConstraint("recipe_id", "tag_code", name=op.f("pk_recipe_tags")),
    )
    # recipe_id は主キーの先頭なので、インデックスは tag_code だけ(DB設計 5章)
    op.create_index(op.f("ix_recipe_tags_tag_code"), "recipe_tags", ["tag_code"])

    op.create_table(
        "recipe_alternatives",
        sa.Column("recipe_id", sa.BigInteger(), nullable=False),
        sa.Column("alternative_recipe_id", sa.BigInteger(), nullable=False),
        sa.Column("dislike_tag_code", sa.String(30), nullable=True),
        *timestamps(),
        sa.CheckConstraint("recipe_id <> alternative_recipe_id", name=op.f("ck_recipe_alternatives_not_self")),
        fk("recipe_alternatives", "recipe_id", "recipes.id", "CASCADE"),
        fk("recipe_alternatives", "alternative_recipe_id", "recipes.id", "CASCADE"),
        fk("recipe_alternatives", "dislike_tag_code", "food_tags.code", "RESTRICT"),
        sa.PrimaryKeyConstraint("recipe_id", "alternative_recipe_id", name=op.f("pk_recipe_alternatives")),
    )
    for column in ("alternative_recipe_id", "dislike_tag_code"):
        op.create_index(op.f(f"ix_recipe_alternatives_{column}"), "recipe_alternatives", [column])


def downgrade() -> None:
    op.drop_table("recipe_alternatives")
    op.drop_table("recipe_tags")
    op.drop_table("recipe_ingredients")
    op.drop_table("recipes")
    op.drop_table("food_tags")
