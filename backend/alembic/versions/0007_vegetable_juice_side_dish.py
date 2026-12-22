"""野菜ジュースを買い物リストの「副菜」のグループに変える(DB設計 v0.5)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29

11/29 ひとみの提案:野菜をとる備えとして、野菜ジュース(vegetable_juice)を
ready_to_eat(そのまま食べられる物)から side_dish(副菜)に数える。
0005 はマージずみなので、0005 は直さずに UPDATE だけのマイグレーションにする。
食事提案はグループを見ないので、影響は買い物リストだけ。
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE subcategories SET stockpile_group_code = 'side_dish' WHERE code = 'vegetable_juice'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE subcategories SET stockpile_group_code = 'ready_to_eat' WHERE code = 'vegetable_juice'"
    )
