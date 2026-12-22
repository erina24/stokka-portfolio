"""Stripe からの通知の受け口(POST /v1/billing/webhook・#40・API設計 §8)

- Firebase のログインの確認はしない(Stripe から直接来るため)。代わりに Stripe の署名を必ず確かめる
- 署名を確かめるため、中身は JSON に直す前の「そのままのバイト」で読む
- エラーの中身(署名・鍵・支払いの情報)は返さない・ログに出さない(えなさんの決まり⑤)
"""

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from core.billing_config import BillingConfig, get_billing_config
from core.billing_webhook import WebhookError, read_subscription_change, verify_webhook
from core.errors import ApiException
from database import get_db
from services.billing_webhook_service import handle_event

router = APIRouter(prefix="/v1/billing", tags=["billing"])

ERROR_MESSAGES = {
    "BILLING_NOT_CONFIGURED": (503, "今は支払いの通知を受けつけていません"),
    "WEBHOOK_SIGNATURE_INVALID": (400, "通知の署名を確かめられませんでした"),
    "WEBHOOK_PAYLOAD_INVALID": (400, "通知の形が正しくありません"),
}


def get_webhook_config() -> BillingConfig | None:
    """鍵の形がおかしいときも「受けつけない」にする(テストでは差しかえる)"""
    try:
        return get_billing_config()
    except RuntimeError:
        return None


@router.post("/webhook", include_in_schema=False)
async def receive_webhook(
    request: Request,
    stripe_signature: str | None = Header(default=None),
    config: BillingConfig | None = Depends(get_webhook_config),
    db: Session = Depends(get_db),
) -> dict:
    payload = await request.body()
    try:
        event = verify_webhook(payload, stripe_signature, config)
    except WebhookError as error:
        status, message = ERROR_MESSAGES.get(error.code, (400, "通知を受けつけられませんでした"))
        raise ApiException(status, error.code, message) from None
    handle_event(db, event, read_subscription_change(event))
    # Stripe には「受けとった」とだけ返す(200 以外だと Stripe がしばらく送り直す)
    return {"received": True}
