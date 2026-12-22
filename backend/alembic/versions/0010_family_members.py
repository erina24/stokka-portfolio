"""家族の表を作る(DB設計 v0.6・4-3・4-4・4-15)

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-29

11/29 ひとみさんの依頼(家族の条件 #32)。家族の API の入出力(PR #99)に合わせて、表だけ作る。
1. family_members(家族1人ずつ):区分は age_groups.code(0〜2歳 infant もふくむ。11/15 決定)
2. member_dislikes(1人ずつの苦手な物):tag_code は候補から選んだときだけ。group_code は
   どのグループの「+ ここに追加」から入れたか(v0.4 で「家族の表を作るときに足す」としていた列)
3. meal_plan_alternative_members(代わりを食べる人。API の member_ids):
   family_members を外部キーで見るので、0006 では作らずここで足した

ほかの表の列は変えていない。downgrade は3つの表を消すだけ。
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# downgrade で消す順(外部キーで見ている側から)
NEW_TABLES = ["meal_plan_alternative_members", "member_dislikes", "family_members"]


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


def check(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def index(table: str, *columns: str) -> None:
    op.create_index(op.f(f"ix_{table}_{'_'.join(columns)}"), table, list(columns))


def upgrade() -> None:
    # --- 1. 家族1人ずつ(4-3) ---
    op.create_table(
        "family_members",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("age_group", sa.String(20), nullable=False),
        # 画面で見分けるためだけ。食事提案には出さない
        sa.Column("nickname", sa.String(10), nullable=True),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        check("family_members", "nickname_not_blank", "nickname IS NULL OR btrim(nickname) <> ''"),
        fk("family_members", "household_id", "households.id", "CASCADE"),
        fk("family_members", "age_group", "age_groups.code", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_family_members")),
    )
    index("family_members", "household_id")
    index("family_members", "age_group")

    # --- 2. 苦手な物(4-4) ---
    op.create_table(
        "member_dislikes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("family_member_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(20), nullable=False),
        sa.Column("tag_code", sa.String(30), nullable=True),
        sa.Column("group_code", sa.String(30), nullable=True),
        *timestamps(),
        check("member_dislikes", "kind", "kind IN ('ingredient', 'flavor')"),
        check("member_dislikes", "name_not_blank", "btrim(name) <> ''"),
        # グループは食材だけ(food_tags.group_code と同じ決まり)
        check("member_dislikes", "group_only_for_ingredient", "group_code IS NULL OR kind = 'ingredient'"),
        # 味付けは候補から選ぶだけ(自由入力なし)なので、tag_code が必ず入る(#99 の決まりと同じ)
        check("member_dislikes", "flavor_needs_tag", "kind = 'ingredient' OR tag_code IS NOT NULL"),
        fk("member_dislikes", "family_member_id", "family_members.id", "CASCADE"),
        fk("member_dislikes", "tag_code", "food_tags.code", "RESTRICT"),
        fk("member_dislikes", "group_code", "food_tag_groups.code", "RESTRICT"),
        sa.UniqueConstraint(
            "family_member_id", "kind", "name", name=op.f("uq_member_dislikes_family_member_id_kind_name")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_member_dislikes")),
    )
    # family_member_id は UNIQUE の先頭なのでいらない。マスターへの外部キーにはインデックス(講師の指摘③)
    index("member_dislikes", "tag_code")
    index("member_dislikes", "group_code")

    # --- 3. 代わりを食べる人(4-15) ---
    op.create_table(
        "meal_plan_alternative_members",
        sa.Column("alternative_id", sa.BigInteger(), nullable=False),
        sa.Column("family_member_id", sa.BigInteger(), nullable=False),
        *timestamps(),
        fk("meal_plan_alternative_members", "alternative_id", "meal_plan_alternatives.id", "CASCADE"),
        # 家族の設定でその人を消したら、前の提案の割り当てからも消える
        fk("meal_plan_alternative_members", "family_member_id", "family_members.id", "CASCADE"),
        sa.PrimaryKeyConstraint(
            "alternative_id", "family_member_id", name=op.f("pk_meal_plan_alternative_members")
        ),
    )
    # 主キーの2番目なので、外部キーのインデックスを別に作る
    index("meal_plan_alternative_members", "family_member_id")


def downgrade() -> None:
    # インデックス・制約は表といっしょに消える
    for table in NEW_TABLES:
        op.drop_table(table)
