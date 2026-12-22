"""食事提案の保存(DB設計 4-13〜4-16)。

meal_plans(提案のまとまり)・meal_plan_items(1食ずつ = API の suggestion_id)・
meal_plan_alternatives(苦手な人の代わり)・meal_plan_stock_uses(1食で使う在庫の割り当て)・
meal_plan_unfilled_slots(3日分で組めなかった枠と理由)。
家庭・種類・モードごとに最新の1回分を、候補ぜんぶ残す。レシピ詳細と「作った」は、この割り当てを使う。
だれが代わりを食べるか(meal_plan_alternative_members)は、家族の表といっしょに 0010 で足した(v0.6)。
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin

MEAL_PLAN_KINDS = ("today", "three_days")
MEAL_PLAN_MODES = ("normal", "no_fire", "no_cooking_water")
# 保存するのは、画面に返せた提案だけ(AI のエラーなどは保存しない)
MEAL_PLAN_STATUSES = ("success", "partial", "not_found")
MEALS = ("breakfast", "lunch", "dinner")


class MealPlan(TimestampMixin, Base):
    """提案のまとまり(4-13)。3日分のときは id が API の plan_id。"""

    __tablename__ = "meal_plans"
    __table_args__ = (
        CheckConstraint("kind IN ('today', 'three_days')", name="kind"),
        CheckConstraint("mode IN ('normal', 'no_fire', 'no_cooking_water')", name="mode"),
        CheckConstraint("status IN ('success', 'partial', 'not_found')", name="status"),
        CheckConstraint(
            "requested_meals IS NULL OR requested_meals BETWEEN 1 AND 9", name="requested_meals_range"
        ),
        CheckConstraint("planned_meals IS NULL OR planned_meals BETWEEN 0 AND 9", name="planned_meals_range"),
        CheckConstraint(
            "planned_meals IS NULL OR requested_meals IS NULL OR planned_meals <= requested_meals",
            name="planned_not_over_requested",
        ),
        CheckConstraint(
            "cooking_water_ml IS NULL OR cooking_water_ml >= 0", name="cooking_water_ml_not_negative"
        ),
        # 家庭・種類・モードごとの最新の1つを探す(household_id が先頭)
        Index(None, "household_id", "kind", "mode"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'normal'"))
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    # 3日分で組みたかった食数(9)と、組めた食数(0〜9)
    requested_meals: Mapped[int | None] = mapped_column(SmallInteger)
    planned_meals: Mapped[int | None] = mapped_column(SmallInteger)
    message: Mapped[str | None] = mapped_column(String(200))
    # 3日分で使う調理の水の合計(プログラムで計算。わからないときは NULL)
    cooking_water_ml: Mapped[int | None] = mapped_column(Integer)
    # この提案が使えなくなる日時(API の SUGGESTION_EXPIRED)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    items: Mapped[list["MealPlanItem"]] = relationship(
        back_populates="meal_plan",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MealPlanItem.id",
    )
    unfilled_slots: Mapped[list["MealPlanUnfilledSlot"]] = relationship(
        back_populates="meal_plan",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MealPlanUnfilledSlot.day",
    )


class MealPlanItem(TimestampMixin, Base):
    """1食ずつ(4-14)。id が API の suggestion_id(今日のごはんの1候補/3日分の1食)。"""

    __tablename__ = "meal_plan_items"
    __table_args__ = (
        CheckConstraint("rank IS NULL OR rank BETWEEN 1 AND 3", name="rank_range"),
        CheckConstraint("day IS NULL OR day BETWEEN 1 AND 3", name="day_range"),
        CheckConstraint("meal IS NULL OR meal IN ('breakfast', 'lunch', 'dinner')", name="meal"),
        # 3日分は「何日目・朝昼晩」をセットで入れる
        CheckConstraint("(day IS NULL) = (meal IS NULL)", name="day_meal_pair"),
        # 今日のごはん(何番目の候補)か、3日分(何日目・朝昼晩)の、どちらか1つ
        CheckConstraint("(rank IS NULL) <> (day IS NULL)", name="rank_or_slot"),
        CheckConstraint("servings > 0", name="servings_positive"),
        # 計算の写しは JSON のオブジェクトだけ(中身の形は API で見る。v1.1)
        CheckConstraint(
            "calculation_snapshot IS NULL OR jsonb_typeof(calculation_snapshot) = 'object'",
            name="calculation_snapshot_object",
        ),
        # 同じ日・同じ時間に2つ入れない(API 7-4)。同じ順位の候補も2つ入れない
        UniqueConstraint("meal_plan_id", "day", "meal"),
        UniqueConstraint("meal_plan_id", "rank"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    meal_plan_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("meal_plans.id", ondelete="CASCADE"), nullable=False
    )
    # 今日のごはんの何番目の候補か(1〜3)
    rank: Mapped[int | None] = mapped_column(SmallInteger)
    # 3日分の何日目か(1〜3)と、朝昼晩(API の meal)
    day: Mapped[int | None] = mapped_column(SmallInteger)
    meal: Mapped[str | None] = mapped_column(String(10))
    # 提案で使われているレシピは消せない(RESTRICT)
    recipe_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # 何人分作るか(大人1.0・子ども0.8 の合計)
    servings: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False)
    # 短い理由(例:「たらこソースの期限が近いため」)
    reason: Mapped[str | None] = mapped_column(String(100))
    # 提案したときの計算の写し(主料理の対象者・追加材料・不足の情報・1食ごとの調理水量など)。
    # 画面に出すだけで、検索・集計には使わない。「作った」で使う個数と version は meal_plan_stock_uses の列に置く(v1.1 #138)
    calculation_snapshot: Mapped[dict | None] = mapped_column(JSONB)

    meal_plan: Mapped[MealPlan] = relationship(back_populates="items")
    alternatives: Mapped[list["MealPlanAlternative"]] = relationship(
        back_populates="meal_plan_item",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MealPlanAlternative.id",
    )
    stock_uses: Mapped[list["MealPlanStockUse"]] = relationship(
        back_populates="meal_plan_item",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MealPlanStockUse.id",
    )


class MealPlanAlternative(TimestampMixin, Base):
    """苦手な人の代わり(4-15)。画面には名前を出さない。"""

    __tablename__ = "meal_plan_alternatives"
    __table_args__ = (CheckConstraint("servings > 0", name="servings_positive"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    meal_plan_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("meal_plan_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipe_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    servings: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False)
    # 「カレーが苦手な人はこちら」
    display_reason: Mapped[str] = mapped_column(String(50), nullable=False)

    meal_plan_item: Mapped[MealPlanItem] = relationship(back_populates="alternatives")
    members: Mapped[list["MealPlanAlternativeMember"]] = relationship(
        back_populates="alternative",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class MealPlanAlternativeMember(TimestampMixin, Base):
    """代わりを食べる人(4-15・v0.6)。API の member_ids。画面には名前を出さない。

    家族の設定でその人を消したら、前の提案の割り当てからも消える(CASCADE)。
    """

    __tablename__ = "meal_plan_alternative_members"

    alternative_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("meal_plan_alternatives.id", ondelete="CASCADE"), primary_key=True
    )
    # 主キーの2番目なので、外部キーのインデックスを別に作る
    family_member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("family_members.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    alternative: Mapped[MealPlanAlternative] = relationship(back_populates="members")


class MealPlanStockUse(TimestampMixin, Base):
    """1食で使う在庫の割り当て(4-16)。提案したときの名前・期限・単位を写して残す。

    「作った」のときは expected_stock_version(NULL なら stock_version)と今の在庫の version をくらべ、
    ちがえば 409(STOCK_CONFLICT)。3日分で前の食事を作ったら、同じ計画のまだ作っていない食事の
    expected_stock_version を、減らしたあとの version に進める(v1.1 #138)。
    """

    __tablename__ = "meal_plan_stock_uses"
    __table_args__ = (
        CheckConstraint("calculation_status IN ('verified', 'unknown')", name="calculation_status"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity_positive"),
        # 計算できない物を 0 にしない(unknown なら個数は NULL)
        CheckConstraint("calculation_status = 'verified' OR quantity IS NULL", name="unknown_has_no_quantity"),
        CheckConstraint("stock_version IS NULL OR stock_version >= 1", name="stock_version_positive"),
        CheckConstraint(
            "expected_stock_version IS NULL OR expected_stock_version >= 1", name="expected_stock_version_positive"
        ),
        # version はふえるだけなので、提案したときより前にはもどらない(v1.1)
        CheckConstraint(
            "expected_stock_version IS NULL OR stock_version IS NULL OR expected_stock_version >= stock_version",
            name="expected_stock_version_not_before",
        ),
        CheckConstraint(
            "expiry_precision IS NULL OR expiry_precision IN ('day', 'month')", name="expiry_precision"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    meal_plan_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("meal_plan_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 在庫を消したら NULL
    stock_item_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stock_items.id", ondelete="SET NULL"), index=True
    )
    # 提案したときの在庫の version(API の stock_version)
    stock_version: Mapped[int | None] = mapped_column(Integer)
    # 「作った」でくらべる在庫の version。提案したときは stock_version と同じ。
    # 3日分で前の食事を作ったら、減らしたあとの version に進める(v1.1 #138)
    expected_stock_version: Mapped[int | None] = mapped_column(Integer)
    # 使う個数(数で管理)。計算できないときは NULL
    quantity: Mapped[int | None] = mapped_column(Integer)
    calculation_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'verified'")
    )
    # 提案したときの商品名・期限・期限の精度・単位
    stock_name: Mapped[str] = mapped_column(String(50), nullable=False)
    expires_on: Mapped[date | None] = mapped_column(Date)
    expiry_precision: Mapped[str | None] = mapped_column(String(10))
    unit_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("units.id", ondelete="RESTRICT"), index=True
    )

    meal_plan_item: Mapped[MealPlanItem] = relationship(back_populates="stock_uses")


class MealPlanUnfilledSlot(TimestampMixin, Base):
    """3日分で組めなかった枠と、その理由(API の unfilled_slots)。提案したときの理由を残す(PR #95 ゆり①)。

    理由のコード(例 INSUFFICIENT_STOCK・INSUFFICIENT_RECIPES)は API で決める。DB は大文字と _ の形だけ見る。
    組めた食事(meal_plan_items)と同じ枠に入れないことは API で守る。
    """

    __tablename__ = "meal_plan_unfilled_slots"
    __table_args__ = (
        CheckConstraint("day BETWEEN 1 AND 3", name="day_range"),
        CheckConstraint("meal IN ('breakfast', 'lunch', 'dinner')", name="meal"),
        CheckConstraint("reason_code ~ '^[A-Z][A-Z_]*$'", name="reason_code_format"),
    )

    # 主キーは (meal_plan_id, day, meal)。同じ日・同じ時間は1つだけ
    meal_plan_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("meal_plans.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    meal: Mapped[str] = mapped_column(String(10), primary_key=True)
    reason_code: Mapped[str] = mapped_column(String(30), nullable=False)

    meal_plan: Mapped[MealPlan] = relationship(back_populates="unfilled_slots")
