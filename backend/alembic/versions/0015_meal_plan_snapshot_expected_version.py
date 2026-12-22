"""食事提案の計算の写しと、3日分で続けて作るときの version を足す(DB設計 v1.1)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-05

- meal_plan_items.calculation_snapshot(jsonb・NULL 可):提案したときの計算の写し(主料理の対象者・追加材料・
  不足の情報・1食ごとの調理水量など)。画面に出すだけで、検索・集計には使わない。中身の形は API(Pydantic)で見る。
  DB は「JSON のオブジェクト」であることだけ見る。#138 ゆりさんの相談①
- meal_plan_stock_uses.expected_stock_version(integer・NULL 可):「作った」でくらべる在庫の version。
  提案したときは stock_version と同じ。3日分で前の食事を作ったら、同じ計画のまだ作っていない食事の行だけ
  減らしたあとの version に進める(stock_version は提案したときのまま変えない)。#138 ゆりさんの相談②
- 前からある行は expected_stock_version = stock_version にする。NULL のときは stock_version でくらべる(今の #136 と同じ)
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("meal_plan_items", sa.Column("calculation_snapshot", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        op.f("ck_meal_plan_items_calculation_snapshot_object"),
        "meal_plan_items",
        "calculation_snapshot IS NULL OR jsonb_typeof(calculation_snapshot) = 'object'",
    )

    op.add_column("meal_plan_stock_uses", sa.Column("expected_stock_version", sa.Integer(), nullable=True))
    op.execute("UPDATE meal_plan_stock_uses SET expected_stock_version = stock_version")
    op.create_check_constraint(
        op.f("ck_meal_plan_stock_uses_expected_stock_version_positive"),
        "meal_plan_stock_uses",
        "expected_stock_version IS NULL OR expected_stock_version >= 1",
    )
    # version はふえるだけなので、提案したときより前にはもどらない
    op.create_check_constraint(
        op.f("ck_meal_plan_stock_uses_expected_stock_version_not_before"),
        "meal_plan_stock_uses",
        "expected_stock_version IS NULL OR stock_version IS NULL OR expected_stock_version >= stock_version",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_meal_plan_stock_uses_expected_stock_version_not_before"), "meal_plan_stock_uses", type_="check"
    )
    op.drop_constraint(
        op.f("ck_meal_plan_stock_uses_expected_stock_version_positive"), "meal_plan_stock_uses", type_="check"
    )
    op.drop_column("meal_plan_stock_uses", "expected_stock_version")
    op.drop_constraint(op.f("ck_meal_plan_items_calculation_snapshot_object"), "meal_plan_items", type_="check")
    op.drop_column("meal_plan_items", "calculation_snapshot")
