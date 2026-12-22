"""在庫の #タグの表を作る(DB設計 v0.7・4-5b・4-5c)

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-30

11/30 ひとみさんの相談。体調別の目じるし(FR-015)を、在庫に自由な「#タグ」を付ける形にする。
1. stock_tags(家庭ごとのタグ):一度使ったタグは、登録・編集のときに候補として出す
2. stock_item_tags(在庫とタグのつながり):在庫一覧でタグを押したときに、しぼりこむために使う

食事提案と期限の表示は今のまま(タグで提案からはずさない)。
「タグでしぼれるのは有料」の確認は、決済とつなぐときに API で足す(表は変えない)。
ほかの表の列は変えていない。downgrade は2つの表を消すだけ。
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# downgrade で消す順(外部キーで見ている側から)
NEW_TABLES = ["stock_item_tags", "stock_tags"]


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


def upgrade() -> None:
    # --- 1. 家庭ごとのタグ(4-5b) ---
    op.create_table(
        "stock_tags",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        # 「#」は付けずに入れる(画面で「#体調不良」のように付けて出す)
        sa.Column("name", sa.String(20), nullable=False),
        *timestamps(),
        # 空・前後の空白はだめ(API で前後の空白を取ってから入れる)
        check("stock_tags", "name_trimmed", "name <> '' AND name = btrim(name)"),
        check("stock_tags", "name_without_hash", "left(name, 1) NOT IN ('#', '＃')"),
        fk("stock_tags", "household_id", "households.id", "CASCADE"),
        # 同じ家庭に同じ名前のタグは1つだけ(候補が重ならないように)
        sa.UniqueConstraint("household_id", "name", name=op.f("uq_stock_tags_household_id_name")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_tags")),
    )
    # household_id は UNIQUE の先頭なので、インデックスを別に作らない

    # --- 2. 在庫とタグのつながり(4-5c) ---
    op.create_table(
        "stock_item_tags",
        sa.Column("stock_item_id", sa.BigInteger(), nullable=False),
        sa.Column("tag_id", sa.BigInteger(), nullable=False),
        *timestamps(),
        # 在庫を消したら、つながりも消える(タグは候補として残る)
        fk("stock_item_tags", "stock_item_id", "stock_items.id", "CASCADE"),
        # タグを消したら、そのタグが付いていた在庫からもはずれる(在庫は残る)
        fk("stock_item_tags", "tag_id", "stock_tags.id", "CASCADE"),
        sa.PrimaryKeyConstraint("stock_item_id", "tag_id", name=op.f("pk_stock_item_tags")),
    )
    # 主キーの2番目なので、タグでしぼるとき・タグを消すとき用にインデックスを作る
    op.create_index(op.f("ix_stock_item_tags_tag_id"), "stock_item_tags", ["tag_id"])


def downgrade() -> None:
    # インデックス・制約は表といっしょに消える
    for table in NEW_TABLES:
        op.drop_table(table)
