"""写真の読み取り・レシピ提案の回数の上限と、予約・確定・解放(#41・API設計 §6-2・§7-7・DB設計 4-2b・4-2c)

使い方(写真 API・提案 API から呼ぶ。12/5 えなさん・ゆりさんと分担を決めた):
    scan_id = reserve(db, household_id, "photo")      # AI を呼ぶ前。枠がなければ 429
    use_id = reserve(db, household_id, "recipe", suggestion_kind="three_days")  # 提案は種類も渡す
    ... AI の読み取り・提案 ...
    complete(db, household_id, "photo", scan_id)      # 正常に返せたら。予約が切れていたら 409
    release(db, household_id, "photo", scan_id)       # 読めない・AI のエラー・候補なしのとき
    usage = get_usage(db, household_id)               # プランの画面の「今月の利用」(GET /v1/billing/usage)

決まり(資料で決まっている部分):
- 家庭の行をロックしてから数える(同時に送られても上限をこえない)。予約したら commit してロックを外す
- 数えるのは「確定(completed)」+「有効な予約(reserved・作ってから〇分以内)」。〇分は app_settings
  - 確定だけで上限 → 429 〇〇_LIMIT_EXCEEDED/有効な予約まで入れると上限 → 429 〇〇_SLOT_BUSY
- 写真:お試し中は「日本時間の1日」で数え(上限は app_settings の trial_daily_photo_limit)、月の回数には入れない(is_counted=false)
         お試しのあとは「日本時間の月」で数える(上限は plans.monthly_photo_limit)
- レシピ提案:お試し中も、いつも「日本時間の月」で数える(上限は plans.monthly_recipe_limit)
- プランは共通の判定(core/entitlement.py)の「いま有効なプラン」を使う(期限が切れたライトは無料の上限)
- 数字はコードに書かない(plans・app_settings を読む)
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from core.errors import ApiException
from models import AppSetting, Household, PhotoScan, Plan, SuggestionUse
from services.entitlement_service import get_entitlement

Kind = Literal["photo", "recipe"]
JST = ZoneInfo("Asia/Tokyo")

LIMIT_ERRORS = {
    "photo": ("PHOTO_LIMIT_EXCEEDED", "写真の読み取りの回数を使い切りました。手入力で登録できます"),
    "recipe": ("RECIPE_LIMIT_EXCEEDED", "今月のレシピの提案の回数を使い切りました"),
}
BUSY_ERRORS = {
    "photo": ("PHOTO_SLOT_BUSY", "ほかの読み取りが終わるまで、少し待ってからもう一度お試しください"),
    "recipe": ("RECIPE_SLOT_BUSY", "ほかの提案が終わるまで、少し待ってからもう一度お試しください"),
}
EXPIRED_ERRORS = {
    "photo": ("PHOTO_RESERVATION_EXPIRED", "読み取りの有効期限が切れました。もう一度お試しください"),
    "recipe": ("RECIPE_RESERVATION_EXPIRED", "提案の有効期限が切れました。もう一度お試しください"),
}


@dataclass(frozen=True)
class Quota:
    """いまの枠。画面の「今月の利用」にも使う"""

    kind: Kind
    period: Literal["day", "month"]  # day=お試し中の写真(1日)/month=それ以外(1か月)
    limit: int
    used: int  # 確定した回数
    reserved: int  # 処理中(有効な予約)の回数

    @property
    def remaining(self) -> int:
        return max(self.limit - self.used, 0)


def _setting(db: Session, key: str) -> int:
    row = db.get(AppSetting, key)
    if row is None:
        raise RuntimeError(f"app_settings に {key} がありません")
    return row.value


def _period_start(now: datetime, period: str) -> datetime:
    """日本時間の今日の0時、または今月1日の0時(UTC で返す)"""
    local = now.astimezone(JST)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "month":
        start = start.replace(day=1)
    return start.astimezone(UTC)


def _table(kind: Kind):
    """写真なら photo_scans(scanned_at)、提案なら suggestion_uses(used_at)"""
    return (PhotoScan, PhotoScan.scanned_at) if kind == "photo" else (SuggestionUse, SuggestionUse.used_at)


def get_quota(db: Session, household_id: int, kind: Kind, now: datetime | None = None) -> Quota:
    """いまの枠を数える(ロックはしない。画面の表示用)"""
    now = now or datetime.now(UTC)
    entitlement = get_entitlement(db, household_id, now=now)
    plan = db.get(Plan, entitlement.plan_code)
    trial_photo = kind == "photo" and entitlement.is_trial
    if trial_photo:
        period, limit = "day", _setting(db, "trial_daily_photo_limit")
    else:
        period = "month"
        limit = plan.monthly_photo_limit if kind == "photo" else plan.monthly_recipe_limit

    table, time_col = _table(kind)
    minutes = _setting(db, f"{kind}_reservation_minutes")
    conditions = [table.household_id == household_id, time_col >= _period_start(now, period)]
    if kind == "photo":
        # お試し中の写真は is_counted=false、それ以外は true の行だけを数える
        conditions.append(PhotoScan.is_counted.is_(not trial_photo))
    rows = db.execute(select(table.status, time_col).where(*conditions)).all()
    used = sum(1 for status, _ in rows if status == "completed")
    reserved = sum(1 for status, at in rows if status == "reserved" and at > now - timedelta(minutes=minutes))
    return Quota(kind=kind, period=period, limit=limit, used=used, reserved=reserved)



def get_usage(db: Session, household_id: int, now: datetime | None = None) -> dict[Kind, Quota]:
    """写真と提案の枠をまとめて返す(ロックはしない。プランの画面の「今月の利用」用)"""
    now = now or datetime.now(UTC)
    return {kind: get_quota(db, household_id, kind, now) for kind in ("photo", "recipe")}


def reserve(
    db: Session,
    household_id: int,
    kind: Kind,
    now: datetime | None = None,
    *,
    suggestion_kind: Literal["today", "three_days"] = "today",
) -> int:
    """枠をとって、予約の ID を返す。枠がなければ 429。最後に commit して家庭のロックを外す
    suggestion_kind は提案のときだけ使う(今日のごはん=today/3日分=three_days)"""
    try:
        # 1. 家庭の行をロック(同じ家庭の予約は順番に処理する)
        if db.scalars(select(Household.id).where(Household.id == household_id).with_for_update()).first() is None:
            raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
        # 時刻はロックをとったあとに決める(ほかの予約を待っているあいだに時間がたっても、古い時刻で数えない)
        now = now or datetime.now(UTC)
        quota = get_quota(db, household_id, kind, now)
        # 2. 確定だけで上限 → LIMIT/予約まで入れて上限 → SLOT_BUSY
        if quota.used >= quota.limit:
            raise ApiException(429, *LIMIT_ERRORS[kind])
        if quota.used + quota.reserved >= quota.limit:
            raise ApiException(429, *BUSY_ERRORS[kind])
        # 3. 予約の行を作る
        if kind == "photo":
            row = PhotoScan(household_id=household_id, scanned_at=now, is_counted=quota.period == "month")
        else:
            row = SuggestionUse(household_id=household_id, used_at=now, kind=suggestion_kind)
        db.add(row)
        db.commit()
        return row.id
    except Exception:
        db.rollback()
        raise


def complete(db: Session, household_id: int, kind: Kind, reservation_id: int, now: datetime | None = None) -> None:
    """正常に返せたら、有効な予約を1回だけ確定する。予約が切れていたら(または、ない・もう確定ずみなら)409"""
    now = now or datetime.now(UTC)
    table, time_col = _table(kind)
    minutes = _setting(db, f"{kind}_reservation_minutes")
    result = db.execute(
        update(table)
        .where(
            table.id == reservation_id,
            table.household_id == household_id,
            table.status == "reserved",
            time_col > now - timedelta(minutes=minutes),
        )
        .values(status="completed", completed_at=now)
    )
    if result.rowcount != 1:
        db.rollback()
        raise ApiException(409, *EXPIRED_ERRORS[kind])
    db.commit()


def release(db: Session, household_id: int, kind: Kind, reservation_id: int) -> int:
    """読めない・AI のエラー・候補なしのとき、予約を消す(回数に数えない)。もうなければ何もしない"""
    table, _ = _table(kind)
    result = db.execute(
        delete(table).where(
            table.id == reservation_id, table.household_id == household_id, table.status == "reserved"
        )
    )
    db.commit()
    return result.rowcount
