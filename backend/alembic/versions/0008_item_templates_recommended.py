"""ひな形に「おすすめ」の印を足す(DB設計 v0.5)

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29

11/29 ひとみの相談①:在庫0で登録する画面で、おすすめのひな形に最初から ✓ を付けておく。
item_templates.is_recommended(boolean・NOT NULL・既定 false)を足す。
どのひな形をおすすめにするか(いまは18品の案)は、ひとみさんが #33 のデータで入れるので、ここでは列だけ。
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 今あるひな形は「おすすめではない」で入る(NULL にしない)
    op.add_column(
        "item_templates",
        sa.Column("is_recommended", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("item_templates", "is_recommended")
