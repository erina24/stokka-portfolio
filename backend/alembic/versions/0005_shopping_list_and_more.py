"""11/30 までの DB の追加をまとめる(DB設計 v0.4)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28

1. 分類を足す:大分類「冷蔵品」(chilled)と小分類(卵・豆腐・納豆・乳製品)、野菜に「冷凍野菜」。36 → 40 種類
2. 在庫が 0 のときは、期限(expires_on・expiry_precision・expiry_type)を入れなくてもよい。
   数量が 1 以上・大袋が「なくなった」以外のときは、今までどおり期限が必須(CHECK)。
   数量が 0 になっても、入っている期限は消さない(ゆり・えな 11/28)
3. 買い物リストを保存する:
   - age_groups(年齢区分と人数の換算・4-10c)をここで作る(買い物リストの計算で使うため)
   - stockpile_groups(備蓄のめやすのグループ):1人1日にどれだけいるか(仮の基準 v0.1)
   - subcategories.stockpile_group_code:小分類がどのグループに入るか(1つの小分類は1つのグループだけ)
   - shopping_lists・shopping_list_items:API が計算した結果(家庭・日数ごとに最新の1つ)
   - 数字はコードに書かず、この表に持つ。変えるときは UPDATE だけでよい
4. plans に月の値段(monthly_price_yen)を足す。stripe_price_id は 0001 からある列で、UNIQUE にする
5. レシピの注意書き(recipes.note)を足す(「温めずに食べられる商品だけ」など。#33 の JSON の note)
6. 苦手な物の候補のグループ(food_tag_groups)と food_tags.group_code を足す(#32 追加の相談)。
   グループは画面のとおりの5つ(案)。どのタグをどのグループに入れるかは #33 のデータで入れる
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# --- 1. 分類 ---

# 大分類の並び順(冷蔵品は 水・飲み物 のあと)
CATEGORY_ORDER = [
    "staple", "fish", "meat", "vegetable", "retort", "soup", "fruit", "drinks", "chilled", "baby", "other",
]
OLD_CATEGORY_ORDER = [code for code in CATEGORY_ORDER if code != "chilled"]

# 新しい小分類:(大分類, コード, 名前)
NEW_SUBCATEGORIES = [
    ("vegetable", "frozen_vegetables", "冷凍野菜"),
    ("chilled", "eggs", "卵"),
    ("chilled", "tofu_and_natto", "豆腐・納豆"),
    ("chilled", "dairy_products", "乳製品"),
]

# 小分類の並び順(40種類)と、備蓄のめやすのグループ(None=どこにも数えない)
SUBCATEGORY_ORDER = [
    ("packaged_rice", "staple"),
    ("alpha_rice", "staple"),
    ("portable_onigiri", "staple"),
    ("rice", "staple"),
    ("emergency_bread", "staple"),
    ("rice_porridge", "staple"),
    ("dried_noodles", "staple"),
    ("flour_and_mochi", "staple"),
    ("instant_noodles", "staple"),
    ("cereal_and_oatmeal", "staple"),
    ("frozen_staples", "staple"),
    ("canned_fish_in_oil", "main_dish"),
    ("canned_fish_seasoned", "main_dish"),
    ("canned_fish_in_water", "main_dish"),
    ("canned_and_processed_meat", "main_dish"),
    ("frozen_meat_dishes", "main_dish"),
    ("canned_beans", "side_dish"),
    ("canned_vegetables", "side_dish"),
    ("vegetable_juice", "ready_to_eat"),
    ("shelf_stable_vegetables", "side_dish"),
    ("frozen_vegetables", "side_dish"),
    ("retort_curry", "main_dish"),
    ("retort_donburi", "main_dish"),
    ("retort_side_dishes", "main_dish"),
    ("pasta_sauce", None),  # 主食といっしょに使う物。1食には数えない
    ("roux", None),
    ("soup_and_miso_soup", "side_dish"),
    ("canned_fruit", "ready_to_eat"),
    ("drinking_water", "water"),
    ("tea_and_drinks", None),  # 水のめやす(1人1日3L)には入れない(v0.3)
    ("eggs", "main_dish"),
    ("tofu_and_natto", "side_dish"),
    ("dairy_products", "ready_to_eat"),
    ("infant_formula", None),  # ミルク・離乳食は、0〜2歳がいるときに在庫の数だけ出す(4-10c)
    ("baby_food", None),
    ("dried_foods", "side_dish"),
    ("long_life_milk_and_soy_milk", "ready_to_eat"),
    ("nutrition_supplements", "ready_to_eat"),
    ("furikake", None),
    ("snacks", "ready_to_eat"),
]
NEW_CODES = [code for _, code, _ in NEW_SUBCATEGORIES]

# --- 3. 買い物リストのマスター ---

# 年齢区分(4-10c・11/15 決定)。portion=ごはんを何人分として数えるか
AGE_GROUPS = [
    ("adult", "大人", "1.0"),
    ("elementary", "小学生", "0.8"),
    ("preschool", "未就学児(3歳以上)", "0.8"),
    ("infant", "0〜2歳", "0.0"),
]

# 備蓄のめやす(仮の基準 v0.1)。(コード, 名前, 1人1日の量, 単位, 年齢の換算を使うか)
# 水は年齢の換算を使わず、家族の実人数で数える(0〜2歳もふくむ。11/16 決定)
STOCKPILE_GROUPS = [
    ("water", "水", "3000", "ml", False),
    ("staple", "主食", "3", "meal", True),
    ("main_dish", "主菜", "3", "meal", True),
    ("side_dish", "副菜", "2", "meal", True),
    ("ready_to_eat", "そのまま食べられる物", "1", "times", True),
]

# --- 6. 苦手な物の候補のグループ(画面の並び) ---
FOOD_TAG_GROUPS = [
    ("vegetables_mushrooms", "野菜・きのこ"),
    ("fish_meat", "魚・肉"),
    ("egg_dairy_soy", "卵・乳・大豆"),
    ("fruit_nuts", "果物・ナッツ"),
    ("snacks_other", "おやつ・そのほか"),
]

# --- 4. プランの値段(円・月)。仮の値(要件定義のまま)。11/26 MTG で見直し中なので、決まったら UPDATE する ---
PLAN_PRICES = {"free": 0, "light": 100, "family": 200}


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


def set_sort_order(table: str, codes: list[str]) -> None:
    for i, code in enumerate(codes, 1):
        op.execute(
            sa.text(f"UPDATE {table} SET sort_order = :s, updated_at = now() WHERE code = :code").bindparams(
                s=i, code=code
            )
        )


def upgrade() -> None:
    # --- 1. 分類 ---
    op.execute("INSERT INTO categories (code, name) VALUES ('chilled', '冷蔵品')")
    set_sort_order("categories", CATEGORY_ORDER)
    for major, code, name in NEW_SUBCATEGORIES:
        op.execute(
            sa.text(
                "INSERT INTO subcategories (category_id, code, name) "
                "SELECT id, :code, :name FROM categories WHERE code = :major"
            ).bindparams(major=major, code=code, name=name)
        )
    set_sort_order("subcategories", [code for code, _ in SUBCATEGORY_ORDER])

    # --- 2. 在庫が 0 のときの期限 ---
    for column in ("expires_on", "expiry_precision"):
        op.alter_column("stock_items", column, nullable=True)
    # 期限と精度は2つセット(日付がないのに「日まで」にならないように)
    op.create_check_constraint(
        op.f("ck_stock_items_expiry_pair"), "stock_items", "(expires_on IS NULL) = (expiry_precision IS NULL)"
    )
    op.create_check_constraint(
        op.f("ck_stock_items_expiry_type_needs_date"), "stock_items", "expiry_type IS NULL OR expires_on IS NOT NULL"
    )
    # 期限を空にできるのは、数量が 0 か、大袋が「なくなった」ときだけ。
    # quantity・remaining_level は片方が NULL なので COALESCE する(NULL のままだと CHECK が通ってしまう)
    op.create_check_constraint(
        op.f("ck_stock_items_expiry_required_when_in_stock"),
        "stock_items",
        "expires_on IS NOT NULL OR COALESCE(quantity = 0, false) OR COALESCE(remaining_level = 'empty', false)",
    )

    # --- 3. 買い物リスト ---
    age_groups = op.create_table(
        "age_groups",
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("name", sa.String(20), nullable=False),
        sa.Column("portion", sa.Numeric(3, 1), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        sa.CheckConstraint("portion >= 0", name=op.f("ck_age_groups_portion_not_negative")),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_age_groups")),
    )
    op.bulk_insert(
        age_groups,
        [
            {"code": code, "name": name, "portion": portion, "sort_order": i}
            for i, (code, name, portion) in enumerate(AGE_GROUPS, 1)
        ],
    )

    stockpile_groups = op.create_table(
        "stockpile_groups",
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("name", sa.String(20), nullable=False),
        sa.Column("daily_amount", sa.Numeric(6, 1), nullable=False),
        sa.Column("amount_unit", sa.String(10), nullable=False),
        sa.Column("uses_age_portion", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        sa.CheckConstraint("daily_amount > 0", name=op.f("ck_stockpile_groups_daily_amount_positive")),
        sa.CheckConstraint(
            "amount_unit IN ('ml', 'meal', 'times')", name=op.f("ck_stockpile_groups_amount_unit")
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_stockpile_groups")),
    )
    op.bulk_insert(
        stockpile_groups,
        [
            {"code": code, "name": name, "daily_amount": amount, "amount_unit": unit,
             "uses_age_portion": uses_portion, "sort_order": i}
            for i, (code, name, amount, unit, uses_portion) in enumerate(STOCKPILE_GROUPS, 1)
        ],
    )

    op.add_column("subcategories", sa.Column("stockpile_group_code", sa.String(20), nullable=True))
    op.create_foreign_key(
        op.f("fk_subcategories_stockpile_group_code_stockpile_groups"),
        "subcategories", "stockpile_groups", ["stockpile_group_code"], ["code"], ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_subcategories_stockpile_group_code"), "subcategories", ["stockpile_group_code"])
    for code, group in SUBCATEGORY_ORDER:
        if group is not None:
            op.execute(
                sa.text("UPDATE subcategories SET stockpile_group_code = :group WHERE code = :code").bindparams(
                    group=group, code=code
                )
            )

    op.create_table(
        "shopping_lists",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("days", sa.SmallInteger(), nullable=False),
        sa.Column("member_count", sa.SmallInteger(), nullable=False),
        sa.Column("total_portion", sa.Numeric(4, 1), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        *timestamps(),
        sa.CheckConstraint("days IN (3, 7)", name=op.f("ck_shopping_lists_days")),
        sa.CheckConstraint("member_count >= 0", name=op.f("ck_shopping_lists_member_count_not_negative")),
        sa.CheckConstraint("total_portion >= 0", name=op.f("ck_shopping_lists_total_portion_not_negative")),
        fk("shopping_lists", "household_id", "households.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shopping_lists")),
        # 家庭・日数ごとに最新の1つだけ(再計算したら上書き)。household_id が先頭なので、別のインデックスはいらない
        sa.UniqueConstraint("household_id", "days", name=op.f("uq_shopping_lists_household_id_days")),
    )

    op.create_table(
        "shopping_list_items",
        sa.Column("shopping_list_id", sa.BigInteger(), nullable=False),
        sa.Column("stockpile_group_code", sa.String(20), nullable=False),
        sa.Column("amount_unit", sa.String(10), nullable=False),
        # 水(ml)は家族が多い・在庫が多いと integer をこえるので bigint(小数は API で整数にしてから入れる)
        sa.Column("required_amount", sa.BigInteger(), nullable=False),
        sa.Column("stock_amount", sa.BigInteger(), nullable=True),
        sa.Column("shortage_amount", sa.BigInteger(), nullable=True),
        sa.Column("stock_unknown_reason", sa.String(50), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "amount_unit IN ('ml', 'meal', 'times')", name=op.f("ck_shopping_list_items_amount_unit")
        ),
        sa.CheckConstraint(
            "required_amount >= 0", name=op.f("ck_shopping_list_items_required_amount_not_negative")
        ),
        sa.CheckConstraint(
            "stock_amount IS NULL OR stock_amount >= 0", name=op.f("ck_shopping_list_items_stock_amount_not_negative")
        ),
        sa.CheckConstraint(
            "shortage_amount IS NULL OR shortage_amount >= 0",
            name=op.f("ck_shopping_list_items_shortage_amount_not_negative"),
        ),
        # 在庫がわからない(NULL)なら、足りない量もわからない(0 にしない)
        sa.CheckConstraint(
            "stock_amount IS NOT NULL OR shortage_amount IS NULL",
            name=op.f("ck_shopping_list_items_unknown_stock_means_unknown_shortage"),
        ),
        # 在庫がわからないときは、わからない理由を必ず入れる(わかるときは入れない)
        sa.CheckConstraint(
            "(stock_amount IS NULL) = (stock_unknown_reason IS NOT NULL)",
            name=op.f("ck_shopping_list_items_unknown_reason_pair"),
        ),
        fk("shopping_list_items", "shopping_list_id", "shopping_lists.id", "CASCADE"),
        fk("shopping_list_items", "stockpile_group_code", "stockpile_groups.code", "RESTRICT"),
        sa.PrimaryKeyConstraint(
            "shopping_list_id", "stockpile_group_code", name=op.f("pk_shopping_list_items")
        ),
    )
    op.create_index(
        op.f("ix_shopping_list_items_stockpile_group_code"), "shopping_list_items", ["stockpile_group_code"]
    )

    # --- 4. プランの値段 ---
    op.add_column(
        "plans", sa.Column("monthly_price_yen", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_plans_monthly_price_yen_not_negative"), "plans", "monthly_price_yen >= 0"
    )
    for code, price in PLAN_PRICES.items():
        op.execute(
            sa.text("UPDATE plans SET monthly_price_yen = :price, updated_at = now() WHERE code = :code").bindparams(
                price=price, code=code
            )
        )
    op.create_unique_constraint(op.f("uq_plans_stripe_price_id"), "plans", ["stripe_price_id"])

    # --- 5. レシピの注意書き ---
    op.add_column("recipes", sa.Column("note", sa.Text(), nullable=True))

    # --- 6. 苦手な物の候補のグループ ---
    groups = op.create_table(
        "food_tag_groups",
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("name", sa.String(20), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_food_tag_groups")),
    )
    op.bulk_insert(
        groups, [{"code": code, "name": name, "sort_order": i} for i, (code, name) in enumerate(FOOD_TAG_GROUPS, 1)]
    )
    op.add_column("food_tags", sa.Column("group_code", sa.String(30), nullable=True))
    op.create_foreign_key(
        op.f("fk_food_tags_group_code_food_tag_groups"),
        "food_tags", "food_tag_groups", ["group_code"], ["code"], ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_food_tags_group_code"), "food_tags", ["group_code"])
    # グループに入れるのは食材だけ(味付けは画面でグループに分けない)
    op.create_check_constraint(
        op.f("ck_food_tags_group_only_for_ingredient"), "food_tags", "group_code IS NULL OR kind = 'ingredient'"
    )


def downgrade() -> None:
    # 期限なしの在庫があるときは、元の情報が消えないように止める(先に期限を入れるか、在庫を消してから)
    no_expiry = op.get_bind().scalar(sa.text("SELECT count(*) FROM stock_items WHERE expires_on IS NULL"))
    if no_expiry:
        raise RuntimeError(
            f"期限なしの在庫が {no_expiry} 件あるので、0004 にもどせません。"
            "期限を入れるか、在庫を消してから downgrade してください。"
        )

    # --- 6 ---
    op.drop_constraint(op.f("ck_food_tags_group_only_for_ingredient"), "food_tags", type_="check")
    op.drop_index(op.f("ix_food_tags_group_code"), table_name="food_tags")
    op.drop_constraint(op.f("fk_food_tags_group_code_food_tag_groups"), "food_tags", type_="foreignkey")
    op.drop_column("food_tags", "group_code")
    op.drop_table("food_tag_groups")

    # --- 5 ---
    op.drop_column("recipes", "note")

    # --- 4 ---
    op.drop_constraint(op.f("uq_plans_stripe_price_id"), "plans", type_="unique")
    op.drop_constraint(op.f("ck_plans_monthly_price_yen_not_negative"), "plans", type_="check")
    op.drop_column("plans", "monthly_price_yen")

    # --- 3 ---
    op.drop_table("shopping_list_items")
    op.drop_table("shopping_lists")
    op.drop_index(op.f("ix_subcategories_stockpile_group_code"), table_name="subcategories")
    op.drop_constraint(
        op.f("fk_subcategories_stockpile_group_code_stockpile_groups"), "subcategories", type_="foreignkey"
    )
    op.drop_column("subcategories", "stockpile_group_code")
    op.drop_table("stockpile_groups")
    op.drop_table("age_groups")

    # --- 2 ---(期限なしの在庫がないことは、いちばん上で確かめた)
    for name in ("expiry_required_when_in_stock", "expiry_type_needs_date", "expiry_pair"):
        op.drop_constraint(op.f(f"ck_stock_items_{name}"), "stock_items", type_="check")
    for column in ("expires_on", "expiry_precision"):
        op.alter_column("stock_items", column, nullable=False)

    # --- 1 ---(新しい分類が在庫で使われていたら RESTRICT で止まる)
    op.execute(
        sa.text("DELETE FROM subcategories WHERE code IN :codes").bindparams(
            sa.bindparam("codes", NEW_CODES, expanding=True)
        )
    )
    op.execute("DELETE FROM categories WHERE code = 'chilled'")
    set_sort_order("subcategories", [code for code, _ in SUBCATEGORY_ORDER if code not in NEW_CODES])
    set_sort_order("categories", OLD_CATEGORY_ORDER)
