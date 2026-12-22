"""決済の API の入出力(API設計 §8・決済・12/3)

- GET /v1/billing/plans:プラン選択の画面に出すプラン(値段はサーバーの DB から。画面の値段は信用しない)
- GET /v1/billing/subscription:いまのプランと共通の判定(core/entitlement.py と同じ形)
- POST /v1/billing/checkout-sessions:Stripe の支払い画面の URL を返す
- GET /v1/billing/usage:プランの画面の「今月の利用」(写真の読み取り・レシピの提案の回数)
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PlanOut(BaseModel):
    code: str
    name: str
    monthly_price_yen: int
    monthly_photo_limit: int
    monthly_recipe_limit: int
    # 支払いボタンを押せるか(無料・鍵がない・Stripe の値段がまだない ときは false)
    can_checkout: bool


class PlansResponse(BaseModel):
    plans: list[PlanOut]


class SubscriptionResponse(BaseModel):
    plan_code: str
    is_trial: bool
    trial_ends_at: datetime
    trial_days_left: int
    paid_features_enabled: bool
    current_period_end: datetime | None
    billing_available: bool
    # 解約が決まっている(期限の日に終わる)か。有料プランが使えるあいだだけ true になる(#40)
    cancel_at_period_end: bool = False


class CheckoutRequest(BaseModel):
    # 知らない項目が来たら 422(家庭 ID や値段を画面から送らせない)
    model_config = ConfigDict(extra="forbid")

    plan_code: str = Field(min_length=1, max_length=20)


class CheckoutResponse(BaseModel):
    # Stripe の支払い画面の URL。画面はここへ移動する
    checkout_url: str


class PortalResponse(BaseModel):
    # Stripe のカスタマーポータル(契約の管理・解約の画面)の URL。画面はここへ移動する
    portal_url: str


class UsageItemOut(BaseModel):
    # day=お試し中の写真(今日の回数)/month=それ以外(今月の回数)
    period: Literal["day", "month"]
    limit: int
    used: int  # 確定した回数(処理中の予約は入れない)
    remaining: int  # 上限 − 確定した回数(0 より小さくしない)


class UsageResponse(BaseModel):
    photo: UsageItemOut
    recipe: UsageItemOut
