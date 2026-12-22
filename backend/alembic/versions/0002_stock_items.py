"""在庫まわりの表を作る(DB設計 4-5〜4-10)

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-20

categories・subcategories・units・storage_locations・item_templates・stock_items。
マスターの初期データ(大分類10・小分類27・単位・保管場所)もここで入れる。
- 大分類・小分類:DB設計 4-6・4-7(11/12・11/15・11/16 の決定)
- 単位・保管場所:DB設計の例(缶・パントリー/冷蔵庫・冷凍庫は 11/15 決定)をもとにした案
- ひな形(item_templates)の中身はひとみさんが用意するので、表だけ作る
- レトルトの小分類はひとみさんが 11/22 までに決める(11/19 MTG)。決まったら新しいマイグレーションで足す
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORIES = [
    ("staple", "主食"),
    ("fish", "魚"),
    ("meat", "肉"),
    ("vegetable", "野菜"),
    ("side_dish", "おかず"),
    ("sauce", "ソース"),
    ("fruit", "果物"),
    ("water", "水"),
    ("baby", "ミルク・離乳食"),
    ("other", "そのほか"),
]

# (大分類 code, 小分類 code, 画面の名前)
SUBCATEGORIES = [
    ("staple", "packaged_rice", "パックご飯"),
    ("staple", "alpha_rice", "アルファ米"),
    ("staple", "portable_onigiri", "携帯おにぎり"),
    ("staple", "rice", "米"),
    ("staple", "emergency_bread", "非常用パン・乾パン"),
    ("staple", "rice_porridge", "おかゆ"),
    ("staple", "dried_noodles", "乾麺"),
    ("staple", "flour_and_mochi", "粉・もち"),
    ("fish", "canned_fish", "魚の缶詰"),
    ("meat", "canned_meat", "肉の缶詰"),
    ("vegetable", "canned_beans", "豆の缶詰"),
    ("vegetable", "canned_vegetables", "野菜の缶詰"),
    ("vegetable", "vegetable_juice", "野菜ジュース"),
    ("vegetable", "shelf_stable_vegetables", "常温野菜"),
    ("side_dish", "retort_meals", "レトルト"),
    ("side_dish", "soup_and_miso_soup", "スープ・みそ汁"),
    ("fruit", "canned_fruit", "果物の缶詰"),
    ("sauce", "pasta_sauce", "パスタソース"),
    ("sauce", "roux", "ルゥ"),
    ("water", "drinking_water", "水"),
    ("other", "dried_foods", "乾物"),
    ("other", "long_life_milk_and_soy_milk", "ロングライフ牛乳・豆乳"),
    ("other", "nutrition_supplements", "栄養補助食品"),
    ("other", "furikake", "ふりかけ"),
    ("other", "snacks", "お菓子"),
    ("baby", "infant_formula", "ミルク"),
    ("baby", "baby_food", "離乳食"),
]

UNITS = [
    ("can", "缶"),
    ("bag", "袋"),
    ("piece", "個"),
    ("bottle", "本"),
    ("pack", "パック"),
    ("box", "箱"),
    ("meal", "食"),
]

STORAGE_LOCATIONS = [
    ("kitchen", "キッチン"),
    ("pantry", "パントリー"),
    ("closet", "押し入れ"),
    ("entrance", "玄関"),
    ("fridge", "冷蔵庫"),
    ("freezer", "冷凍庫"),
    ("other", "その他"),
]


def timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def code_master(name: str, code_len: int, name_len: int) -> sa.Table:
    """id・code・name・sort_order の形のマスターを作る。"""
    return op.create_table(
        name,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(code_len), nullable=False),
        sa.Column("name", sa.String(name_len), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
        sa.UniqueConstraint("code", name=op.f(f"uq_{name}_code")),
    )


def rows(items: list[tuple[str, str]]) -> list[dict]:
    return [{"code": code, "name": name, "sort_order": i} for i, (code, name) in enumerate(items, 1)]


def fk(table: str, column: str, ref: str, ondelete: str) -> sa.ForeignKeyConstraint:
    ref_table = ref.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column], [ref], name=op.f(f"fk_{table}_{column}_{ref_table}"), ondelete=ondelete
    )


def upgrade() -> None:
    categories = code_master("categories", 20, 20)
    op.bulk_insert(categories, rows(CATEGORIES))

    op.create_table(
        "subcategories",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("name", sa.String(30), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        fk("subcategories", "category_id", "categories.id", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subcategories")),
        sa.UniqueConstraint("code", name=op.f("uq_subcategories_code")),
    )
    op.create_index(op.f("ix_subcategories_category_id"), "subcategories", ["category_id"])
    # 大分類の id は identity で決まるので、code から引いて入れる
    for i, (major, code, name) in enumerate(SUBCATEGORIES, 1):
        op.execute(
            sa.text(
                "INSERT INTO subcategories (category_id, code, name, sort_order) "
                "SELECT id, :code, :name, :sort_order FROM categories WHERE code = :major"
            ).bindparams(major=major, code=code, name=name, sort_order=i)
        )

    units = code_master("units", 20, 10)
    op.bulk_insert(units, rows(UNITS))
    storage_locations = code_master("storage_locations", 20, 20)
    op.bulk_insert(storage_locations, rows(STORAGE_LOCATIONS))

    op.create_table(
        "item_templates",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("subcategory_id", sa.BigInteger(), nullable=True),
        sa.Column("quantity_type", sa.String(10), server_default=sa.text("'count'"), nullable=False),
        sa.Column("content_amount", sa.Numeric(8, 2), nullable=True),
        sa.Column("content_unit", sa.String(10), nullable=True),
        sa.Column("unit_id", sa.BigInteger(), nullable=True),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        sa.CheckConstraint("quantity_type IN ('count', 'bulk')", name=op.f("ck_item_templates_quantity_type")),
        sa.CheckConstraint(
            "content_amount IS NULL OR content_amount > 0",
            name=op.f("ck_item_templates_content_amount_positive"),
        ),
        sa.CheckConstraint(
            "content_unit IS NULL OR content_unit IN ('g', 'ml')", name=op.f("ck_item_templates_content_unit")
        ),
        sa.CheckConstraint(
            "(content_amount IS NULL) = (content_unit IS NULL)", name=op.f("ck_item_templates_content_pair")
        ),
        fk("item_templates", "category_id", "categories.id", "RESTRICT"),
        fk("item_templates", "subcategory_id", "subcategories.id", "RESTRICT"),
        fk("item_templates", "unit_id", "units.id", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_item_templates")),
    )
    for column in ("category_id", "subcategory_id", "unit_id"):
        op.create_index(op.f(f"ix_item_templates_{column}"), "item_templates", [column])

    op.create_table(
        "stock_items",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("category_major_custom", sa.String(20), nullable=True),
        sa.Column("subcategory_id", sa.BigInteger(), nullable=True),
        sa.Column("quantity_type", sa.String(10), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("unit_id", sa.BigInteger(), nullable=True),
        sa.Column("remaining_level", sa.String(10), nullable=True),
        sa.Column("content_amount", sa.Numeric(8, 2), nullable=True),
        sa.Column("content_unit", sa.String(10), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=False),
        sa.Column("expiry_precision", sa.String(10), server_default=sa.text("'day'"), nullable=False),
        sa.Column("expiry_type", sa.String(20), server_default=sa.text("'best_before'"), nullable=True),
        sa.Column("storage_location_id", sa.BigInteger(), nullable=True),
        sa.Column("item_template_id", sa.BigInteger(), nullable=True),
        sa.Column("input_method", sa.String(10), server_default=sa.text("'manual'"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        *timestamps(),
        sa.CheckConstraint(
            "(quantity_type = 'count' AND quantity IS NOT NULL AND unit_id IS NOT NULL"
            " AND remaining_level IS NULL)"
            " OR (quantity_type = 'bulk' AND remaining_level IS NOT NULL AND quantity IS NULL"
            " AND unit_id IS NULL)",
            name=op.f("ck_stock_items_quantity_type_fields"),
        ),
        sa.CheckConstraint(
            "quantity IS NULL OR quantity BETWEEN 0 AND 999", name=op.f("ck_stock_items_quantity_range")
        ),
        sa.CheckConstraint(
            "remaining_level IS NULL OR remaining_level IN ('full', 'half', 'low', 'empty')",
            name=op.f("ck_stock_items_remaining_level"),
        ),
        sa.CheckConstraint(
            "content_amount IS NULL OR content_amount > 0", name=op.f("ck_stock_items_content_amount_positive")
        ),
        sa.CheckConstraint(
            "content_unit IS NULL OR content_unit IN ('g', 'ml')", name=op.f("ck_stock_items_content_unit")
        ),
        sa.CheckConstraint(
            "(content_amount IS NULL) = (content_unit IS NULL)", name=op.f("ck_stock_items_content_pair")
        ),
        sa.CheckConstraint(
            "expiry_precision IN ('day', 'month')", name=op.f("ck_stock_items_expiry_precision")
        ),
        sa.CheckConstraint(
            "expiry_type IS NULL OR expiry_type IN ('best_before', 'use_by')",
            name=op.f("ck_stock_items_expiry_type"),
        ),
        sa.CheckConstraint(
            "input_method IN ('manual', 'template', 'photo')", name=op.f("ck_stock_items_input_method")
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_stock_items_version_positive")),
        fk("stock_items", "household_id", "households.id", "CASCADE"),
        fk("stock_items", "category_id", "categories.id", "RESTRICT"),
        fk("stock_items", "subcategory_id", "subcategories.id", "RESTRICT"),
        fk("stock_items", "unit_id", "units.id", "RESTRICT"),
        fk("stock_items", "storage_location_id", "storage_locations.id", "RESTRICT"),
        fk("stock_items", "item_template_id", "item_templates.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_items")),
    )
    op.create_index("ix_stock_items_household_id_expires_on", "stock_items", ["household_id", "expires_on"])
    for column in ("category_id", "subcategory_id", "unit_id", "storage_location_id", "item_template_id"):
        op.create_index(op.f(f"ix_stock_items_{column}"), "stock_items", [column])


def downgrade() -> None:
    op.drop_table("stock_items")
    op.drop_table("item_templates")
    op.drop_table("storage_locations")
    op.drop_table("units")
    op.drop_table("subcategories")
    op.drop_table("categories")
