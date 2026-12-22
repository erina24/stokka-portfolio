"""食材の分類を 11/21 の決定に合わせる・お米の目安の期限(DB設計 v0.3)

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-21

- 大分類:ソース → レトルト・ルゥ(retort)、おかず → スープ・汁物(soup)、水 → 水・飲み物(drinks)
- 小分類:27 → 36(ひとみ 11/21 13:44 の決定)。名前が変わった・分けた物は、今の行のコードを変える
  (在庫が入っていても、外部キーのつながりは切れない)
- 今の在庫で、新しい小分類のどれか決められない物(「魚の缶詰」「レトルト」)は、小分類を未設定(NULL)にして、
  利用者に選び直してもらう(#62 ゆり・えな 11/21)。「レトルト」の在庫は大分類をレトルト・ルゥにする
- 期限の種類に estimated(目安)を足す。精米時期だけわかるお米などに使う(画面は「推奨される食べきり目安」)
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 大分類:(今のコード, 新しいコード, 新しい名前, 並び順)
CATEGORY_CHANGES = [
    ("side_dish", "soup", "スープ・汁物", 6),
    ("sauce", "retort", "レトルト・ルゥ", 5),
    ("water", "drinks", "水・飲み物", 8),
]
OLD_CATEGORIES = {"side_dish": ("おかず", 5), "sauce": ("ソース", 6), "water": ("水", 8)}

# 小分類:(大分類, コード, 名前, 今のコード)。今のコードが None の物は新しく足す。並び順はこの順
SUBCATEGORIES = [
    ("staple", "packaged_rice", "パックご飯", "packaged_rice"),
    ("staple", "alpha_rice", "アルファ米", "alpha_rice"),
    ("staple", "portable_onigiri", "携帯おにぎり", "portable_onigiri"),
    ("staple", "rice", "米", "rice"),
    ("staple", "emergency_bread", "非常用パン・乾パン", "emergency_bread"),
    ("staple", "rice_porridge", "おかゆ", "rice_porridge"),
    ("staple", "dried_noodles", "乾麺", "dried_noodles"),
    ("staple", "flour_and_mochi", "粉・もち", "flour_and_mochi"),
    ("staple", "instant_noodles", "インスタント麺", None),
    ("staple", "cereal_and_oatmeal", "シリアル・オートミール", None),
    ("staple", "frozen_staples", "冷凍・チルドの主食", None),
    ("fish", "canned_fish_in_oil", "魚の缶詰(油漬)", "canned_fish"),
    ("fish", "canned_fish_seasoned", "魚の缶詰(味付け)", None),
    ("fish", "canned_fish_in_water", "魚の缶詰(水煮)", None),
    ("meat", "canned_and_processed_meat", "肉の缶詰・加工品", "canned_meat"),
    ("meat", "frozen_meat_dishes", "冷凍の肉のおかず", None),
    ("vegetable", "canned_beans", "豆の缶詰", "canned_beans"),
    ("vegetable", "canned_vegetables", "野菜の缶詰", "canned_vegetables"),
    ("vegetable", "vegetable_juice", "野菜ジュース", "vegetable_juice"),
    ("vegetable", "shelf_stable_vegetables", "常温野菜", "shelf_stable_vegetables"),
    ("retort", "retort_curry", "レトルトカレー・ハヤシ・シチュー", "retort_meals"),
    ("retort", "retort_donburi", "レトルト丼の具", None),
    ("retort", "retort_side_dishes", "レトルトおかず", None),
    ("retort", "pasta_sauce", "パスタソース", "pasta_sauce"),
    ("retort", "roux", "ルゥ", "roux"),
    ("soup", "soup_and_miso_soup", "スープ・みそ汁", "soup_and_miso_soup"),
    ("fruit", "canned_fruit", "果物の缶詰", "canned_fruit"),
    ("drinks", "drinking_water", "水", "drinking_water"),
    ("drinks", "tea_and_drinks", "お茶・飲み物", None),
    ("baby", "infant_formula", "ミルク", "infant_formula"),
    ("baby", "baby_food", "離乳食", "baby_food"),
    ("other", "dried_foods", "乾物", "dried_foods"),
    ("other", "long_life_milk_and_soy_milk", "ロングライフ牛乳・豆乳", "long_life_milk_and_soy_milk"),
    ("other", "nutrition_supplements", "栄養補助食品", "nutrition_supplements"),
    ("other", "furikake", "ふりかけ", "furikake"),
    ("other", "snacks", "お菓子", "snacks"),
]

# downgrade:(今のコード, 0002 のコード, 0002 の名前, 0002 の大分類)。大分類のコードは、まだ 0003 の物
OLD_SUBCATEGORIES = [
    ("canned_fish_in_oil", "canned_fish", "魚の缶詰", "fish"),
    ("canned_and_processed_meat", "canned_meat", "肉の缶詰", "meat"),
    ("retort_curry", "retort_meals", "レトルト", "soup"),  # soup は downgrade で side_dish(おかず)にもどる
]
# 0002 の小分類の並び順
OLD_ORDER = [
    "packaged_rice", "alpha_rice", "portable_onigiri", "rice", "emergency_bread", "rice_porridge",
    "dried_noodles", "flour_and_mochi", "canned_fish", "canned_meat", "canned_beans", "canned_vegetables",
    "vegetable_juice", "shelf_stable_vegetables", "retort_meals", "soup_and_miso_soup", "canned_fruit",
    "pasta_sauce", "roux", "drinking_water", "dried_foods", "long_life_milk_and_soy_milk",
    "nutrition_supplements", "furikake", "snacks", "infant_formula", "baby_food",
]

EXPIRY_TYPE_CHECK = "ck_stock_items_expiry_type"

# 新しい分け方のどれか決められない小分類(在庫の小分類を未設定にする)
AMBIGUOUS_SUBCATEGORIES = ["canned_fish", "retort_meals"]


def upgrade() -> None:
    for old, new, name, sort_order in CATEGORY_CHANGES:
        op.execute(
            sa.text("UPDATE categories SET code = :new, name = :name, sort_order = :s, updated_at = now() WHERE code = :old")
            .bindparams(old=old, new=new, name=name, s=sort_order)
        )

    # 「レトルト」の在庫は、おかず(→ スープ・汁物)ではなく、レトルト・ルゥに入れる(version は下で1回だけふやす)
    op.execute(
        "UPDATE stock_items SET category_id = (SELECT id FROM categories WHERE code = 'retort') "
        "WHERE subcategory_id = (SELECT id FROM subcategories WHERE code = 'retort_meals')"
    )
    # 油漬・味付け・水煮や、カレー・丼の具などのどれか決められないので、小分類を未設定にする(自動で決めない)
    op.execute(
        sa.text(
            "UPDATE stock_items SET subcategory_id = NULL, version = version + 1, updated_at = now() "
            "WHERE subcategory_id IN (SELECT id FROM subcategories WHERE code IN :codes)"
        ).bindparams(sa.bindparam("codes", value=AMBIGUOUS_SUBCATEGORIES, expanding=True))
    )

    for i, (major, code, name, old) in enumerate(SUBCATEGORIES, 1):
        params = {"major": major, "code": code, "name": name, "s": i}
        if old is None:
            op.execute(
                sa.text(
                    "INSERT INTO subcategories (category_id, code, name, sort_order) "
                    "SELECT id, :code, :name, :s FROM categories WHERE code = :major"
                ).bindparams(**params)
            )
        else:
            op.execute(
                sa.text(
                    "UPDATE subcategories SET code = :code, name = :name, sort_order = :s, updated_at = now(), "
                    "category_id = (SELECT id FROM categories WHERE code = :major) WHERE code = :old"
                ).bindparams(old=old, **params)
            )

    op.drop_constraint(op.f(EXPIRY_TYPE_CHECK), "stock_items", type_="check")
    op.create_check_constraint(
        op.f(EXPIRY_TYPE_CHECK),
        "stock_items",
        "expiry_type IS NULL OR expiry_type IN ('best_before', 'use_by', 'estimated')",
    )


def downgrade() -> None:
    # 目安(estimated)の在庫は、期限の種類を「なし」にもどす
    op.execute("UPDATE stock_items SET expiry_type = NULL WHERE expiry_type = 'estimated'")
    op.drop_constraint(op.f(EXPIRY_TYPE_CHECK), "stock_items", type_="check")
    op.create_check_constraint(
        op.f(EXPIRY_TYPE_CHECK), "stock_items", "expiry_type IS NULL OR expiry_type IN ('best_before', 'use_by')"
    )

    # 新しく足した小分類を消す(在庫で使われていたら RESTRICT で止まる)
    new_codes = [code for _, code, _, old in SUBCATEGORIES if old is None]
    op.execute(
        sa.text("DELETE FROM subcategories WHERE code IN :codes").bindparams(
            sa.bindparam("codes", new_codes, expanding=True)
        )
    )
    for code, old, name, major in OLD_SUBCATEGORIES:
        op.execute(
            sa.text(
                "UPDATE subcategories SET code = :old, name = :name, updated_at = now(), "
                "category_id = (SELECT id FROM categories WHERE code = :major) WHERE code = :code"
            ).bindparams(code=code, old=old, name=name, major=major)
        )
    for i, code in enumerate(OLD_ORDER, 1):
        op.execute(sa.text("UPDATE subcategories SET sort_order = :s WHERE code = :code").bindparams(s=i, code=code))

    for old, new, _, _ in CATEGORY_CHANGES:
        name, sort_order = OLD_CATEGORIES[old]
        op.execute(
            sa.text(
                "UPDATE categories SET code = :old, name = :name, sort_order = :s, updated_at = now() WHERE code = :new"
            ).bindparams(old=old, new=new, name=name, s=sort_order)
        )
