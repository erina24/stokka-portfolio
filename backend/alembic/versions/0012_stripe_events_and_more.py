"""Stripe の通知の表・電子レンジ・お試し2週間・買い物リストの理由をまとめて直す(DB設計 v0.8)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-02

1. stripe_webhook_events(Stripe の通知を受けとった記録)を作る(11/30 決定)
   同じ通知が2回来ても1回だけ処理するために、stripe_event_id を UNIQUE にする
2. recipes.cooking_method に「電子レンジ」を足す(ひとみさん #118 のお願い)
3. お試しの日数 app_settings.trial_days を 7 → 14 にする(要件定義 v0.8・ゆりさん #84)
4. 買い物リスト(ゆりさん #84 ②)
   - 在庫がわからない理由を、1つのグループに複数入れられるようにする
     (stock_unknown_reason 1つ → stock_unknown_reasons 配列。今の行の理由は配列に移す)
   - 小分類が入っていない在庫(どのグループにも数えられない在庫)を shopping_list_unclassified_stocks に残し、
     もう一度開いたときも「分類の確認が必要な在庫」として、どの在庫かを出せるようにする(ゆりさん #123 のコメント)
5. ライトの月の値段 plans.monthly_price_yen を 100 → 300 円にする(ひとみさん #123 のお願い・11/30 MTG の料金)
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_COOKING_METHODS = ("非加熱", "湯せん", "湯沸かし・茹でる・煮る", "炒める")
NEW_COOKING_METHODS = (*OLD_COOKING_METHODS, "電子レンジ")


def in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    # --- 1. Stripe の通知の記録(4-10f) ---
    op.create_table(
        "stripe_webhook_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        # Stripe の通知 ID(evt_...)。同じ通知が何回来ても1行だけ
        sa.Column("stripe_event_id", sa.String(255), nullable=False),
        # 通知の種類(例:checkout.session.completed・customer.subscription.deleted)
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        # 処理が終わった日時。NULL=受けとったが、まだ処理が終わっていない(失敗したときも NULL のまま)
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "stripe_event_id <> '' AND event_type <> ''", name=op.f("ck_stripe_webhook_events_not_empty")
        ),
        sa.UniqueConstraint("stripe_event_id", name=op.f("uq_stripe_webhook_events_stripe_event_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stripe_webhook_events")),
    )
    # 家庭への外部キーは持たない(家庭が消えても、どの通知を処理したかは残す)

    # --- 2. 作り方に「電子レンジ」 ---
    op.drop_constraint(op.f("ck_recipes_cooking_method"), "recipes", type_="check")
    op.create_check_constraint(
        op.f("ck_recipes_cooking_method"), "recipes", in_list("cooking_method", NEW_COOKING_METHODS)
    )

    # --- 3. お試しは2週間 ---
    op.execute("UPDATE app_settings SET value = 14, updated_at = now() WHERE key = 'trial_days'")

    # --- 5. ライトは月300円 ---
    op.execute("UPDATE plans SET monthly_price_yen = 300, updated_at = now() WHERE code = 'light'")

    # --- 4. 買い物リスト ---
    op.add_column(
        "shopping_list_items",
        sa.Column(
            "stock_unknown_reasons",
            postgresql.ARRAY(sa.String(50)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.execute(
        "UPDATE shopping_list_items SET stock_unknown_reasons = ARRAY[stock_unknown_reason] "
        "WHERE stock_unknown_reason IS NOT NULL"
    )
    op.drop_constraint(op.f("ck_shopping_list_items_unknown_reason_pair"), "shopping_list_items", type_="check")
    op.drop_column("shopping_list_items", "stock_unknown_reason")
    # 在庫がわからないときだけ、理由が1つ以上ある
    op.create_check_constraint(
        op.f("ck_shopping_list_items_unknown_reasons_pair"),
        "shopping_list_items",
        "(stock_amount IS NULL) = (cardinality(stock_unknown_reasons) > 0)",
    )
    # 配列の中に NULL・空の文字を入れない
    op.create_check_constraint(
        op.f("ck_shopping_list_items_unknown_reasons_not_empty"),
        "shopping_list_items",
        "array_position(stock_unknown_reasons, NULL) IS NULL AND array_position(stock_unknown_reasons, '') IS NULL",
    )

    op.create_table(
        "shopping_list_unclassified_stocks",
        sa.Column("shopping_list_id", sa.BigInteger(), nullable=False),
        sa.Column("stock_item_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        # 買い物リストを消したら(再計算で入れかえたら)いっしょに消える
        sa.ForeignKeyConstraint(
            ["shopping_list_id"], ["shopping_lists.id"],
            name=op.f("fk_shopping_list_unclassified_stocks_shopping_list_id_shopping_lists"), ondelete="CASCADE",
        ),
        # 在庫を消したら、この一覧からもはずれる(消えた在庫は出さない)
        sa.ForeignKeyConstraint(
            ["stock_item_id"], ["stock_items.id"],
            name=op.f("fk_shopping_list_unclassified_stocks_stock_item_id_stock_items"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "shopping_list_id", "stock_item_id", name=op.f("pk_shopping_list_unclassified_stocks")
        ),
    )
    # 主キーの2番目なので、在庫を消すとき(CASCADE)用にインデックスを作る
    op.create_index(
        op.f("ix_shopping_list_unclassified_stocks_stock_item_id"),
        "shopping_list_unclassified_stocks",
        ["stock_item_id"],
    )


def downgrade() -> None:
    # 「電子レンジ」のレシピがあると、もとの CHECK に入らないので、何も変える前に止める
    bind = op.get_bind()
    count = bind.execute(sa.text("SELECT count(*) FROM recipes WHERE cooking_method = '電子レンジ'")).scalar()
    if count:
        raise RuntimeError(
            f"作り方が「電子レンジ」のレシピが {count} 件あります。直すか消してから、もう一度 downgrade してください"
        )

    # --- 4. 買い物リスト(理由は最初の1つだけ残す) ---
    # 12/2 の形(件数の列)で上げた DB でももどせるように、IF EXISTS にする(#123 レビューの直し)
    op.execute("DROP TABLE IF EXISTS shopping_list_unclassified_stocks")
    op.execute("ALTER TABLE shopping_lists DROP COLUMN IF EXISTS unclassified_stock_count")

    op.add_column("shopping_list_items", sa.Column("stock_unknown_reason", sa.String(50), nullable=True))
    op.execute(
        "UPDATE shopping_list_items SET stock_unknown_reason = stock_unknown_reasons[1] "
        "WHERE cardinality(stock_unknown_reasons) > 0"
    )
    op.drop_constraint(
        op.f("ck_shopping_list_items_unknown_reasons_not_empty"), "shopping_list_items", type_="check"
    )
    op.drop_constraint(op.f("ck_shopping_list_items_unknown_reasons_pair"), "shopping_list_items", type_="check")
    op.drop_column("shopping_list_items", "stock_unknown_reasons")
    op.create_check_constraint(
        op.f("ck_shopping_list_items_unknown_reason_pair"),
        "shopping_list_items",
        "(stock_amount IS NULL) = (stock_unknown_reason IS NOT NULL)",
    )

    # --- 5. ライトの値段を100円にもどす ---
    op.execute("UPDATE plans SET monthly_price_yen = 100, updated_at = now() WHERE code = 'light'")

    # --- 3. お試しを7日にもどす ---
    op.execute("UPDATE app_settings SET value = 7, updated_at = now() WHERE key = 'trial_days'")

    # --- 2. 作り方を4つにもどす ---
    op.drop_constraint(op.f("ck_recipes_cooking_method"), "recipes", type_="check")
    op.create_check_constraint(
        op.f("ck_recipes_cooking_method"), "recipes", in_list("cooking_method", OLD_COOKING_METHODS)
    )

    # --- 1. Stripe の通知の記録 ---
    op.drop_table("stripe_webhook_events")
