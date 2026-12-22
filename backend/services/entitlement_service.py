"""家庭の「共通の判定」を DB から読む(決済・12/3)

- households(plan_code・trial_started_at・current_period_end)と app_settings(trial_days)を読み、
  core/entitlement.py の judge_entitlement で判定する
- お試しの日数は app_settings の trial_days だけを正にする(コードに 14 などを書かない・API設計 §8「設定値は1か所」)
- 家庭のデータは、かならず household_id でしぼる
"""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from core.billing_config import get_billing_config
from core.entitlement import Entitlement, judge_entitlement
from core.errors import ApiException
from models import AppSetting, Household

TRIAL_DAYS_KEY = "trial_days"


def _billing_available() -> bool:
    """決済の鍵が入っていて、支払いができるか。鍵の形がおかしいときも「できない」にする(鍵の値は出さない)"""
    try:
        return get_billing_config() is not None
    except RuntimeError:
        return False


def get_entitlement(db: Session, household_id: int, now: datetime | None = None) -> Entitlement:
    """家庭の判定を返す。now はテストのときだけ渡す(ふだんは今の時刻)"""
    household = db.get(Household, household_id)
    if household is None:
        raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")

    setting = db.get(AppSetting, TRIAL_DAYS_KEY)
    if setting is None:
        # マイグレーション(0006)で入るはずの値。ないときは設定のまちがいなので、止めて気づけるようにする
        raise RuntimeError("app_settings に trial_days がありません")

    return judge_entitlement(
        plan_code=household.plan_code,
        trial_started_at=household.trial_started_at,
        current_period_end=household.current_period_end,
        trial_days=setting.value,
        now=now or datetime.now(UTC),
        billing_available=_billing_available(),
    )
