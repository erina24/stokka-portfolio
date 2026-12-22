"""解約が決まっているか(期限の日に終わるか)を家庭に足す(#40・12/14 ひとみ)

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-15

- households.cancel_at_period_end(boolean・NOT NULL・はじめは false)
  - Stripe のカスタマーポータルで「期限の日に解約」したら true(通知・ポータルから戻ったときの反映で入る)
  - 解約を取り消したら false、契約が終わって無料にもどったら false
  - プランの画面で「〇月〇日まで使えます(更新はされません)」を出すのに使う
- 12/14 Discord:ゆりさん・ぱんさん ✅(列の名前・型・初期値)。ゆりさんの人数の保存はマイグレーションを足さない予定
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "households",
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("households", "cancel_at_period_end")
