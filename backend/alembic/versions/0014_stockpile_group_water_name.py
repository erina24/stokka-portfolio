"""備蓄のめやすのグループ「水」の名前を「水・飲み物」にする(DB設計 v1.0)

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-05

- stockpile_groups の water の name を「水」→「水・飲み物」にする(モック v1.0 のおすすめの備蓄・画面設計 UI-018 に合わせる。#73)
- code(water)と数え方は変えない。水のめやすに数えるのは小分類 drinking_water だけのまま
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE stockpile_groups SET name = '水・飲み物' WHERE code = 'water'")


def downgrade() -> None:
    op.execute("UPDATE stockpile_groups SET name = '水' WHERE code = 'water'")
