"""食事提案の保存・利用回数・「作った」の記録の表を作る(DB設計 v0.5)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29

1. app_settings(あとから変える数字・4-10d):お試しの日数・写真の予約の分数 など。数字はコードに書かない
2. 利用回数(4-2b・4-2c・4-2d):
   - photo_scans(写真の読み取りの記録)・suggestion_uses(レシピ提案の記録)
     処理の前に reserved で枠をとり、返せたら completed にする。数えるのは completed だけ
   - usage_notices(のこり回数のポップアップを出した記録。同じ月・同じ回数は1回だけ)
   - 1か月の上限は今までどおり plans(monthly_photo_limit・monthly_recipe_limit)に持つ。
     11/30 の講義で変わっても、plans を UPDATE するだけでよい
3. 食事提案の保存(4-13〜4-16):
   - meal_plans(提案のまとまり)・meal_plan_items(1食ずつ = API の suggestion_id)
   - meal_plan_alternatives(苦手な人の代わり)。だれが代わりを食べるか(meal_plan_alternative_members)は、
     家族の表(family_members)を作るときに足す
   - meal_plan_stock_uses(1食で使う在庫の割り当て。提案したときの名前・期限・単位を写して残す)
   - meal_plan_unfilled_slots(3日分で組めなかった枠と、その理由。API の unfilled_slots。PR #95 ゆり①)
4. 「作った」の記録(4-17):cook_logs・cook_log_items
   - cook_log_items.stock_item_id は外部キーにしない(在庫を消しても ID を残す。11/16 決定)
   - 何人分作ったか(cook_logs.servings)も写して残す(提案が消えても分かるように。v0.5)
   - どの提案から作ったか(cook_logs.suggestion_id)も写して残す。meal_plan_item_id は提案が消えると NULL になるが、
     suggestion_id は外部キーにしないので、同じキーの再送で1回目の suggestion_id を返せる(PR #95 ゆり②)
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# あとから変える数字(4-10d)。(key, value, note)
APP_SETTINGS = [
    ("trial_days", 7, "お試しの日数(登録した日から)"),
    ("trial_daily_photo_limit", 30, "お試し中の写真の1日の回数"),
    ("photo_reservation_minutes", 5, "写真の予約(処理中の枠)が有効な分数"),
    ("recipe_reservation_minutes", 5, "レシピ提案の予約(処理中の枠)が有効な分数"),
    ("notice_popup_max_remaining", 3, "のこり回数がこの数以下のしきい値はポップアップ"),
]

# 作った順の逆で消す(downgrade)
NEW_TABLES = [
    "cook_log_items",
    "cook_logs",
    "meal_plan_unfilled_slots",
    "meal_plan_stock_uses",
    "meal_plan_alternatives",
    "meal_plan_items",
    "meal_plans",
    "usage_notices",
    "suggestion_uses",
    "photo_scans",
    "app_settings",
]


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


def id_column() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False)


def pk(table: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))


def reservation_table(table: str, time_column: str, extra: list) -> None:
    """写真とレシピ提案の記録(同じ形)。reserved=処理中の枠/completed=1回として確定。"""
    op.create_table(
        table,
        id_column(),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        *extra,
        sa.Column(time_column, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("status", sa.String(10), server_default=sa.text("'reserved'"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        *timestamps(),
        check(table, "status", "status IN ('reserved', 'completed')"),
        # 確定した行だけ確定の日時がある
        check(table, "completed_at_pair", "(status = 'completed') = (completed_at IS NOT NULL)"),
        fk(table, "household_id", "households.id", "CASCADE"),
        pk(table),
    )
    # 今月の回数を数える。household_id が先頭なので、household_id だけのインデックスはいらない
    index(table, "household_id", time_column)


def upgrade() -> None:
    # --- 1. あとから変える数字 ---
    app_settings = op.create_table(
        "app_settings",
        sa.Column("key", sa.String(50), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(100), nullable=True),
        *timestamps(),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_settings")),
    )
    op.bulk_insert(app_settings, [{"key": k, "value": v, "note": n} for k, v, n in APP_SETTINGS])

    # --- 2. 利用回数 ---
    reservation_table(
        "photo_scans",
        "scanned_at",
        # お試しの1週間だけ false(お試しは月の回数ではなく、1日の回数で数える)
        [sa.Column("is_counted", sa.Boolean(), server_default=sa.text("true"), nullable=False)],
    )
    reservation_table(
        "suggestion_uses",
        "used_at",
        [sa.Column("kind", sa.String(20), nullable=False)],
    )
    op.create_check_constraint(
        op.f("ck_suggestion_uses_kind"), "suggestion_uses", "kind IN ('today', 'three_days')"
    )

    op.create_table(
        "usage_notices",
        id_column(),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("year_month", sa.CHAR(7), nullable=False),
        sa.Column("remaining", sa.SmallInteger(), nullable=False),
        sa.Column("shown_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        *timestamps(),
        check("usage_notices", "kind", "kind IN ('photo', 'recipe')"),
        # 日本時間の月(例 2026-11)
        check("usage_notices", "year_month_format", "year_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'"),
        check("usage_notices", "remaining_not_negative", "remaining >= 0"),
        fk("usage_notices", "household_id", "households.id", "CASCADE"),
        pk("usage_notices"),
        # 同じ月・同じ回数のポップアップは1回だけ。household_id が先頭なのでインデックスはいらない
        sa.UniqueConstraint(
            "household_id", "kind", "year_month", "remaining",
            name=op.f("uq_usage_notices_household_id_kind_year_month_remaining"),
        ),
    )

    # --- 3. 食事提案の保存 ---
    op.create_table(
        "meal_plans",
        id_column(),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("mode", sa.String(20), server_default=sa.text("'normal'"), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("requested_meals", sa.SmallInteger(), nullable=True),
        sa.Column("planned_meals", sa.SmallInteger(), nullable=True),
        sa.Column("message", sa.String(200), nullable=True),
        sa.Column("cooking_water_ml", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        *timestamps(),
        check("meal_plans", "kind", "kind IN ('today', 'three_days')"),
        check("meal_plans", "mode", "mode IN ('normal', 'no_fire', 'no_cooking_water')"),
        # 保存するのは、画面に返せた提案だけ(AI のエラーなどは保存しない)
        check("meal_plans", "status", "status IN ('success', 'partial', 'not_found')"),
        check("meal_plans", "requested_meals_range", "requested_meals IS NULL OR requested_meals BETWEEN 1 AND 9"),
        check("meal_plans", "planned_meals_range", "planned_meals IS NULL OR planned_meals BETWEEN 0 AND 9"),
        check(
            "meal_plans", "planned_not_over_requested",
            "planned_meals IS NULL OR requested_meals IS NULL OR planned_meals <= requested_meals",
        ),
        check("meal_plans", "cooking_water_ml_not_negative", "cooking_water_ml IS NULL OR cooking_water_ml >= 0"),
        fk("meal_plans", "household_id", "households.id", "CASCADE"),
        pk("meal_plans"),
    )
    # 家庭・種類・モードごとの最新の1つを探す(household_id が先頭)
    index("meal_plans", "household_id", "kind", "mode")

    op.create_table(
        "meal_plan_items",
        id_column(),
        sa.Column("meal_plan_id", sa.BigInteger(), nullable=False),
        sa.Column("rank", sa.SmallInteger(), nullable=True),
        sa.Column("day", sa.SmallInteger(), nullable=True),
        sa.Column("meal", sa.String(10), nullable=True),
        sa.Column("recipe_id", sa.BigInteger(), nullable=False),
        sa.Column("servings", sa.Numeric(4, 1), nullable=False),
        sa.Column("reason", sa.String(100), nullable=True),
        *timestamps(),
        check("meal_plan_items", "rank_range", "rank IS NULL OR rank BETWEEN 1 AND 3"),
        check("meal_plan_items", "day_range", "day IS NULL OR day BETWEEN 1 AND 3"),
        check("meal_plan_items", "meal", "meal IS NULL OR meal IN ('breakfast', 'lunch', 'dinner')"),
        # 3日分は「何日目・朝昼晩」をセットで入れる
        check("meal_plan_items", "day_meal_pair", "(day IS NULL) = (meal IS NULL)"),
        # 今日のごはん(何番目の候補)か、3日分(何日目・朝昼晩)の、どちらか1つ
        check("meal_plan_items", "rank_or_slot", "(rank IS NULL) <> (day IS NULL)"),
        check("meal_plan_items", "servings_positive", "servings > 0"),
        fk("meal_plan_items", "meal_plan_id", "meal_plans.id", "CASCADE"),
        # 提案で使われているレシピは消せない(seed を入れ直すときは code で UPDATE する)
        fk("meal_plan_items", "recipe_id", "recipes.id", "RESTRICT"),
        pk("meal_plan_items"),
        # 同じ日・同じ時間に2つ入れない(API 7-4)。同じ順位の候補も2つ入れない
        sa.UniqueConstraint("meal_plan_id", "day", "meal", name=op.f("uq_meal_plan_items_meal_plan_id_day_meal")),
        sa.UniqueConstraint("meal_plan_id", "rank", name=op.f("uq_meal_plan_items_meal_plan_id_rank")),
    )
    index("meal_plan_items", "recipe_id")

    op.create_table(
        "meal_plan_alternatives",
        id_column(),
        sa.Column("meal_plan_item_id", sa.BigInteger(), nullable=False),
        sa.Column("recipe_id", sa.BigInteger(), nullable=False),
        sa.Column("servings", sa.Numeric(4, 1), nullable=False),
        sa.Column("display_reason", sa.String(50), nullable=False),
        *timestamps(),
        check("meal_plan_alternatives", "servings_positive", "servings > 0"),
        fk("meal_plan_alternatives", "meal_plan_item_id", "meal_plan_items.id", "CASCADE"),
        fk("meal_plan_alternatives", "recipe_id", "recipes.id", "RESTRICT"),
        pk("meal_plan_alternatives"),
    )
    index("meal_plan_alternatives", "meal_plan_item_id")
    index("meal_plan_alternatives", "recipe_id")

    op.create_table(
        "meal_plan_stock_uses",
        id_column(),
        sa.Column("meal_plan_item_id", sa.BigInteger(), nullable=False),
        sa.Column("stock_item_id", sa.BigInteger(), nullable=True),
        sa.Column("stock_version", sa.Integer(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("calculation_status", sa.String(20), server_default=sa.text("'verified'"), nullable=False),
        sa.Column("stock_name", sa.String(50), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("expiry_precision", sa.String(10), nullable=True),
        sa.Column("unit_id", sa.BigInteger(), nullable=True),
        *timestamps(),
        check("meal_plan_stock_uses", "calculation_status", "calculation_status IN ('verified', 'unknown')"),
        check("meal_plan_stock_uses", "quantity_positive", "quantity IS NULL OR quantity > 0"),
        # 計算できない物を 0 にしない(unknown なら個数は NULL)
        check(
            "meal_plan_stock_uses", "unknown_has_no_quantity",
            "calculation_status = 'verified' OR quantity IS NULL",
        ),
        check("meal_plan_stock_uses", "stock_version_positive", "stock_version IS NULL OR stock_version >= 1"),
        check(
            "meal_plan_stock_uses", "expiry_precision",
            "expiry_precision IS NULL OR expiry_precision IN ('day', 'month')",
        ),
        fk("meal_plan_stock_uses", "meal_plan_item_id", "meal_plan_items.id", "CASCADE"),
        # 在庫を消したら NULL(提案したときの名前・期限は、この表に写してあるので残る)
        fk("meal_plan_stock_uses", "stock_item_id", "stock_items.id", "SET NULL"),
        fk("meal_plan_stock_uses", "unit_id", "units.id", "RESTRICT"),
        pk("meal_plan_stock_uses"),
    )
    for column in ("meal_plan_item_id", "stock_item_id", "unit_id"):
        index("meal_plan_stock_uses", column)

    # 3日分で組めなかった枠(API の unfilled_slots)。理由は提案したときの物を残す(PR #95 ゆり①)
    op.create_table(
        "meal_plan_unfilled_slots",
        sa.Column("meal_plan_id", sa.BigInteger(), nullable=False),
        sa.Column("day", sa.SmallInteger(), nullable=False),
        sa.Column("meal", sa.String(10), nullable=False),
        sa.Column("reason_code", sa.String(30), nullable=False),
        *timestamps(),
        check("meal_plan_unfilled_slots", "day_range", "day BETWEEN 1 AND 3"),
        check("meal_plan_unfilled_slots", "meal", "meal IN ('breakfast', 'lunch', 'dinner')"),
        # 理由のコードは API で決める(例 INSUFFICIENT_STOCK・INSUFFICIENT_RECIPES)。ここでは形だけ見る
        check("meal_plan_unfilled_slots", "reason_code_format", "reason_code ~ '^[A-Z][A-Z_]*$'"),
        fk("meal_plan_unfilled_slots", "meal_plan_id", "meal_plans.id", "CASCADE"),
        # 同じ日・同じ時間は1つだけ。meal_plan_id が先頭なのでインデックスはいらない
        sa.PrimaryKeyConstraint("meal_plan_id", "day", "meal", name=op.f("pk_meal_plan_unfilled_slots")),
    )

    # --- 4. 「作った」の記録 ---
    op.create_table(
        "cook_logs",
        id_column(),
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("meal_plan_item_id", sa.BigInteger(), nullable=True),
        sa.Column("recipe_id", sa.BigInteger(), nullable=False),
        sa.Column("servings", sa.Numeric(4, 1), nullable=False),
        # 作ったときの suggestion_id(= meal_plan_item_id)。外部キーにしない(提案が消えても残す)
        sa.Column("suggestion_id", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), server_default=sa.text("'completed'"), nullable=False),
        sa.Column("cooked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        *timestamps(),
        check("cook_logs", "status", "status IN ('completed')"),
        check("cook_logs", "servings_positive", "servings > 0"),
        # 提案が残っているあいだは、2つの値は同じ
        check(
            "cook_logs", "suggestion_id_matches_item",
            "meal_plan_item_id IS NULL OR meal_plan_item_id = suggestion_id",
        ),
        fk("cook_logs", "household_id", "households.id", "CASCADE"),
        # 提案が消えても「作った」の記録は残す
        fk("cook_logs", "meal_plan_item_id", "meal_plan_items.id", "SET NULL"),
        fk("cook_logs", "recipe_id", "recipes.id", "RESTRICT"),
        pk("cook_logs"),
        # 同じキーで2回減らさない(API 7-6)。household_id が先頭なのでインデックスはいらない
        sa.UniqueConstraint(
            "household_id", "idempotency_key", name=op.f("uq_cook_logs_household_id_idempotency_key")
        ),
    )
    index("cook_logs", "meal_plan_item_id")
    index("cook_logs", "recipe_id")

    op.create_table(
        "cook_log_items",
        id_column(),
        sa.Column("cook_log_id", sa.BigInteger(), nullable=False),
        # 外部キーにしない(在庫を消しても、同じキーの再送で1回目と同じ stock_id を返す。11/16 決定)
        sa.Column("stock_item_id", sa.BigInteger(), nullable=True),
        sa.Column("requested_quantity", sa.Integer(), nullable=True),
        sa.Column("deducted_quantity", sa.Integer(), nullable=True),
        sa.Column("shortage_quantity", sa.Integer(), nullable=True),
        sa.Column("remaining_level_after", sa.String(10), nullable=True),
        sa.Column("quantity_after", sa.Integer(), nullable=True),
        sa.Column("version_after", sa.Integer(), nullable=True),
        sa.Column("unit_id", sa.BigInteger(), nullable=True),
        sa.Column("reason_code", sa.String(30), nullable=True),
        *timestamps(),
        check("cook_log_items", "requested_quantity_not_negative", "requested_quantity IS NULL OR requested_quantity >= 0"),
        check("cook_log_items", "deducted_quantity_not_negative", "deducted_quantity IS NULL OR deducted_quantity >= 0"),
        check("cook_log_items", "shortage_quantity_not_negative", "shortage_quantity IS NULL OR shortage_quantity >= 0"),
        # 在庫はマイナスにしない
        check("cook_log_items", "quantity_after_not_negative", "quantity_after IS NULL OR quantity_after >= 0"),
        check("cook_log_items", "version_after_positive", "version_after IS NULL OR version_after >= 1"),
        # 減らしたかった数 = 実際に減らした数 + 足りなかった数(3つともわかるとき)
        check(
            "cook_log_items", "quantities_add_up",
            "requested_quantity IS NULL OR deducted_quantity IS NULL OR shortage_quantity IS NULL"
            " OR requested_quantity = deducted_quantity + shortage_quantity",
        ),
        check(
            "cook_log_items", "remaining_level_after",
            "remaining_level_after IS NULL OR remaining_level_after IN ('full', 'half', 'low', 'empty')",
        ),
        check(
            "cook_log_items", "reason_code",
            "reason_code IS NULL OR reason_code IN ('INSUFFICIENT_STOCK', 'CALCULATION_UNKNOWN')",
        ),
        # 足りなかったときは、かならず理由を入れる
        check(
            "cook_log_items", "shortage_needs_reason",
            "COALESCE(shortage_quantity, 0) = 0 OR reason_code IS NOT NULL",
        ),
        fk("cook_log_items", "cook_log_id", "cook_logs.id", "CASCADE"),
        fk("cook_log_items", "unit_id", "units.id", "RESTRICT"),
        pk("cook_log_items"),
    )
    index("cook_log_items", "cook_log_id")
    index("cook_log_items", "unit_id")


def downgrade() -> None:
    # 表を消すだけ(ほかの表の列は変えていない)。インデックス・制約は表といっしょに消える。
    # IF EXISTS:PR #95 のレビューで表を足す前の 0006 を入れた DB でも、もどせるように
    for table in NEW_TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
