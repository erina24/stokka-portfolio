"""plans・households・users を作る(DB設計 4-1・4-2・4-10b)

Revision ID: 0001
Revises:
Create Date: 2026-11-18

plans の初期データもここで入れる。households.plan_code のデフォルトが 'free' で、
外部キーで plans を見るため、家庭を作る前に plans の行が必要になる。
回数は 11/18 の合意(DB設計 v0.2.4)と、11/18 夜のひとみさんの決定(レシピの回数・お知らせの数。DB設計 v0.2.5)の値。あとから変えるときは新しいマイグレーションで UPDATE する。
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    plans = op.create_table(
        "plans",
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("name", sa.String(20), nullable=False),
        sa.Column("monthly_photo_limit", sa.Integer(), nullable=False),
        sa.Column("monthly_recipe_limit", sa.Integer(), nullable=False),
        sa.Column(
            "photo_notice_thresholds",
            postgresql.ARRAY(sa.SmallInteger()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "recipe_notice_thresholds",
            postgresql.ARRAY(sa.SmallInteger()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("stripe_price_id", sa.String(255), nullable=True),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_plans")),
    )
    op.bulk_insert(
        plans,
        [
            {"code": "free", "name": "無料", "monthly_photo_limit": 5, "monthly_recipe_limit": 30,
             "photo_notice_thresholds": [3, 1], "recipe_notice_thresholds": [10, 5, 3, 1], "sort_order": 1},
            {"code": "light", "name": "ライト", "monthly_photo_limit": 30, "monthly_recipe_limit": 60,
             "photo_notice_thresholds": [10, 5, 3, 1], "recipe_notice_thresholds": [20, 10, 5, 3, 1], "sort_order": 2},
            {"code": "family", "name": "ファミリー", "monthly_photo_limit": 100, "monthly_recipe_limit": 90,
             "photo_notice_thresholds": [20, 10, 5, 3, 1], "recipe_notice_thresholds": [20, 10, 5, 3, 1], "sort_order": 3},
        ],
    )

    op.create_table(
        "households",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("cooking_time_minutes", sa.SmallInteger(), nullable=True),
        sa.Column("plan_code", sa.String(20), server_default=sa.text("'free'"), nullable=False),
        sa.Column("trial_started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("trial_notice_shown_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stripe_customer_id", sa.String(255), nullable=True),
        sa.Column("stripe_subscription_id", sa.String(255), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "cooking_time_minutes IS NULL OR cooking_time_minutes IN (10, 20, 30)",
            name=op.f("ck_households_cooking_time_minutes"),
        ),
        sa.ForeignKeyConstraint(
            ["plan_code"], ["plans.code"],
            name=op.f("fk_households_plan_code_plans"), ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_households")),
    )
    op.create_index(op.f("ix_households_plan_code"), "households", ["plan_code"])

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("firebase_uid", sa.String(128), nullable=False),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.String(255), nullable=True),
        *timestamps(),
        sa.ForeignKeyConstraint(
            ["household_id"], ["households.id"],
            name=op.f("fk_users_household_id_households"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("firebase_uid", name=op.f("uq_users_firebase_uid")),
    )
    op.create_index(op.f("ix_users_household_id"), "users", ["household_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_users_household_id"), table_name="users")
    op.drop_table("users")
    op.drop_index(op.f("ix_households_plan_code"), table_name="households")
    op.drop_table("households")
    op.drop_table("plans")
