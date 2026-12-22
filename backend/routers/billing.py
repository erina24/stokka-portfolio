"""決済の API(API設計 §8・決済・12/3)

- ログインが必要。家庭はトークンの人から決める(画面から送られた家庭 ID は使わない)
- POST /v1/billing/webhook(Stripe からの通知)は routers/billing_webhook.py(#100)
- 支払いのあとは、アプリから Stripe に結果を聞いて反映する(…/sync・12/5 講師のアドバイス)
- 解約は、Stripe のカスタマーポータルの解約の画面へ移す(POST /v1/billing/portal-sessions・12/14〜15)。
  戻ったら POST /v1/billing/subscription/sync/解約の取り消しは POST /v1/billing/subscription/resume
- 回数(今月の利用)は services/usage_service.py で数える(Stripe は使わない)
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from routers.family import get_current_household_id
from schemas.billing import (
    CheckoutRequest,
    CheckoutResponse,
    PlansResponse,
    PortalResponse,
    SubscriptionResponse,
    UsageItemOut,
    UsageResponse,
)
from services import usage_service
from services.billing_service import BillingService

router = APIRouter(prefix="/v1/billing", tags=["billing"])


def get_billing_service(db: Session = Depends(get_db)) -> BillingService:
    return BillingService(db)


@router.get("/plans", response_model=PlansResponse)
def get_plans(
    _household_id: int = Depends(get_current_household_id),
    service: BillingService = Depends(get_billing_service),
) -> PlansResponse:
    return service.list_plans()


@router.get("/subscription", response_model=SubscriptionResponse)
def get_subscription(
    household_id: int = Depends(get_current_household_id),
    service: BillingService = Depends(get_billing_service),
) -> SubscriptionResponse:
    return service.get_subscription(household_id)



@router.get("/usage", response_model=UsageResponse)
def get_usage(
    household_id: int = Depends(get_current_household_id),
    db: Session = Depends(get_db),
) -> UsageResponse:
    """プランの画面の「今月の利用」。写真の読み取り・レシピの提案の回数を返す"""
    usage = usage_service.get_usage(db, household_id)
    items = {
        kind: UsageItemOut(period=quota.period, limit=quota.limit, used=quota.used, remaining=quota.remaining)
        for kind, quota in usage.items()
    }
    return UsageResponse(**items)

@router.post("/checkout-sessions", response_model=CheckoutResponse)
def post_checkout_session(
    request: CheckoutRequest,
    household_id: int = Depends(get_current_household_id),
    service: BillingService = Depends(get_billing_service),
) -> CheckoutResponse:
    return service.create_checkout_session(household_id, request.plan_code)


@router.post("/checkout-sessions/{session_id}/sync", response_model=SubscriptionResponse)
def post_checkout_session_sync(
    session_id: str,
    household_id: int = Depends(get_current_household_id),
    service: BillingService = Depends(get_billing_service),
) -> SubscriptionResponse:
    """支払いのあとの画面(/plans/success?session_id=…)から呼ぶ。Stripe に結果を聞いて反映し、今の契約を返す"""
    return service.sync_checkout_session(household_id, session_id)


@router.post("/portal-sessions", response_model=PortalResponse)
def post_portal_session(
    household_id: int = Depends(get_current_household_id),
    service: BillingService = Depends(get_billing_service),
) -> PortalResponse:
    """プランの画面の「解約する」から呼ぶ。Stripe のカスタマーポータルの解約の画面の URL を返す"""
    return service.create_portal_session(household_id)


@router.post("/subscription/sync", response_model=SubscriptionResponse)
def post_subscription_sync(
    household_id: int = Depends(get_current_household_id),
    service: BillingService = Depends(get_billing_service),
) -> SubscriptionResponse:
    """カスタマーポータルから戻ったとき(/plans?from=portal)に呼ぶ。Stripe に契約の中身を聞いて反映し、今の契約を返す"""
    return service.sync_subscription(household_id)


@router.post("/subscription/resume", response_model=SubscriptionResponse)
def post_subscription_resume(
    household_id: int = Depends(get_current_household_id),
    service: BillingService = Depends(get_billing_service),
) -> SubscriptionResponse:
    """プランの画面の「解約を取り消す」から呼ぶ。期限の日のあとも続けるようにして、今の契約を返す"""
    return service.resume_subscription(household_id)
