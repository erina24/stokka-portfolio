"""有料の機能が使えるか・お試し中か を決める「共通の判定」(決済・12/3)

- 買い物リスト・用途タグ・プラン選択の画面で、同じ判定を使う(ゆりさん #84 ③ → ひとみが決済の中で作る)
- 画面にもそのまま使える形で返す(GET /v1/billing/subscription の中身にもする予定)
- DB を読まない「計算だけ」の関数にしておく。DB から値を集めるのは services/entitlement_service.py
- 時刻は、かならずタイムゾーンつき(UTC など)で受けとる。タイムゾーンなしは まちがいのもとなので受けつけない

【決まったこと(12/3 ゆりさん賛成・相談)】
- 有料の機能が使える = 「有料プランで、期限の日時を過ぎていない」または「お試し中」
- 有料プランでも期限の日時(current_period_end)が入っていないときは「使えない」
  (支払いの通知が失敗したときに、使い続けられないようにするため。webhook で必ず期限を入れる)
- 有料プランの期限が過ぎていたら、画面には無料(free)として返す
- お試しの日数は DB の設定値(app_settings)を読む

【お試しの数え方(12/12 ひとみ決定)】
- 登録した日はおまけ。登録した日(日本時間)の翌日から trial_days 日のあいだ、その最後の日の 23:59:59 まで使える
  例:12/11 20:00 に登録 → 12/25 23:59:59 まで(画面は「12月25日まで」)
- のこり日数は日付で数える(最後の日 − 今日)。登録した日は 14日、最後の日は 0日
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

FREE_PLAN_CODE = "free"
# お試しの日付は日本時間で数える
JST = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class Entitlement:
    """判定の結果。そのまま API の返事(JSON)にできる形"""

    # いま有効なプラン(有料の期限が過ぎていたら free)
    plan_code: str
    # お試し中か
    is_trial: bool
    # お試しで使える最後の日時(最後の日の 23:59:59・日本時間)
    trial_ends_at: datetime
    # お試しの のこり日数(最後の日 − 今日 を日付で数える。最後の日は 0。終わったら 0)
    trial_days_left: int
    # 有料の機能(買い物リストの計算し直し・用途タグ など)が使えるか
    paid_features_enabled: bool
    # 有料プランが使える最後の日時(解約しても、この日時までは使える)。無料なら None
    current_period_end: datetime | None
    # 決済の鍵が入っていて、支払いができるか(鍵がないときは、プラン選択の画面で支払いボタンを止める)
    billing_available: bool


def _require_aware(name: str, value: datetime | None) -> None:
    # タイムゾーンなしの日時は、どこの時刻かわからないので受けつけない
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise ValueError(f"{name} はタイムゾーンつきの日時にしてください")


def judge_entitlement(
    *,
    plan_code: str,
    trial_started_at: datetime,
    current_period_end: datetime | None,
    trial_days: int,
    now: datetime,
    billing_available: bool,
) -> Entitlement:
    """家庭の値から、有料の機能が使えるか・お試し中か を決める"""
    _require_aware("trial_started_at", trial_started_at)
    _require_aware("current_period_end", current_period_end)
    _require_aware("now", now)
    if trial_days < 0:
        raise ValueError("trial_days は 0 以上にしてください")

    # お試し:登録した日(日本時間)の翌日から trial_days 日目の 23:59:59 まで(日数は app_settings で変えられる)
    # trial_days が 0 のときは、お試しはない(登録した日時で終わり)
    if trial_days == 0:
        trial_ends_at = trial_started_at
        last_day = None
    else:
        last_day = trial_started_at.astimezone(JST).date() + timedelta(days=trial_days)
        trial_ends_at = datetime.combine(last_day, time(23, 59, 59), tzinfo=JST)
    is_trial = last_day is not None and trial_started_at <= now <= trial_ends_at
    trial_days_left = (last_day - now.astimezone(JST).date()).days if is_trial else 0

    # 有料プラン:期限の日時が入っていて、まだ過ぎていなければ使える(期限が入っていなければ使えない)
    is_paid_plan = plan_code != FREE_PLAN_CODE
    paid_active = is_paid_plan and current_period_end is not None and now < current_period_end

    return Entitlement(
        plan_code=plan_code if paid_active else FREE_PLAN_CODE,
        is_trial=is_trial,
        trial_ends_at=trial_ends_at,
        trial_days_left=trial_days_left,
        paid_features_enabled=paid_active or is_trial,
        current_period_end=current_period_end if paid_active else None,
        billing_available=billing_available,
    )
