"""ファミリーの月の値段を 200 → 500 円にする(DB設計 v0.9)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-05

- ファミリーの月の値段 plans.monthly_price_yen を 200 → 500 円にする(ひとみさんのお願い・12/4)
- Stripe の値段の ID(stripe_price_id)は、seed で入れる PR(ひとみさん担当)で入れるので、ここでは変えない
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE plans SET monthly_price_yen = 500, updated_at = now() WHERE code = 'family'")


def downgrade() -> None:
    op.execute("UPDATE plans SET monthly_price_yen = 200, updated_at = now() WHERE code = 'family'")
