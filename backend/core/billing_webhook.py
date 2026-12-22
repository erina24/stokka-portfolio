"""Stripe からの通知(webhook)を受けとる前の確認と、中身の読みとり(#40)

- ここは「確かめる・読みとる」だけ。DB への保存は services/billing_webhook_service.py、
  受け口は routers/billing_webhook.py(POST /v1/billing/webhook)
- API設計 §8:webhook は Firebase の認証の対象外。代わりに Stripe の署名を必ず確かめる
- 署名・鍵・支払いの情報は、エラーの文やログに出さない(えなさんの決まり⑤)
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

import stripe

from core.billing_config import BillingConfig

# 署名の時刻が、これより古い通知は受けつけない(Stripe の標準と同じ5分)
SIGNATURE_TOLERANCE_SECONDS = 300
HANDLED_EVENT_TYPES = {
    "checkout.session.completed",
    # 契約ができたとき(created)にも、プランと期限を入れる
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
}
_HOUSEHOLD_ID = re.compile(r"^[1-9][0-9]{0,18}$")


class WebhookError(Exception):
    """通知を受けつけられないとき。code はエラーの種類(API の error.code に使う)"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def verify_webhook(payload: bytes, signature: str | None, config: BillingConfig | None) -> dict:
    """署名を確かめて、通知の中身(dict)を返す。確かめられなければ WebhookError"""
    if config is None or not config.webhook_enabled:
        raise WebhookError("BILLING_NOT_CONFIGURED")
    if not signature:
        raise WebhookError("WEBHOOK_SIGNATURE_INVALID")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        raise WebhookError("WEBHOOK_PAYLOAD_INVALID") from None
    try:
        stripe.WebhookSignature.verify_header(
            text, signature, config.webhook_secret, SIGNATURE_TOLERANCE_SECONDS
        )
    except stripe.SignatureVerificationError:
        raise WebhookError("WEBHOOK_SIGNATURE_INVALID") from None
    try:
        event = json.loads(text)
    except json.JSONDecodeError:
        raise WebhookError("WEBHOOK_PAYLOAD_INVALID") from None
    if not isinstance(event, dict) or not isinstance(event.get("id"), str) or not isinstance(event.get("type"), str):
        raise WebhookError("WEBHOOK_PAYLOAD_INVALID")
    return event


@dataclass(frozen=True)
class SubscriptionChange:
    """契約の状態を変えるのに使う情報。プランは price_id から plans 表で決める(このあとの PR)"""

    event_id: str
    event_type: str
    household_id: int | None
    customer_id: str | None
    subscription_id: str | None
    price_id: str | None
    status: str | None
    # 有料プランが使える最後の日時(Stripe の current_period_end)。わからなければ None
    current_period_end: datetime | None = None
    # 解約が決まっている(期限の日に終わる)か。ポータルで「請求期間の終了時」に解約すると true(#40)
    cancel_at_period_end: bool = False


def _household_id(value: object) -> int | None:
    # 決済画面を作るとき、client_reference_id と metadata.household_id に家庭の ID を入れておく前提
    if isinstance(value, str) and _HOUSEHOLD_ID.match(value):
        return int(value)
    return None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _period_end(obj: dict, item: dict) -> datetime | None:
    """期限の日時を読む。Stripe の新しい API では契約の明細(items)の方に入っているので、両方を見る"""
    for value in (obj.get("current_period_end"), item.get("current_period_end")):
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return datetime.fromtimestamp(value, tz=UTC)
    return None


def _cancel_scheduled(obj: dict) -> bool:
    """解約が決まっているか。Stripe の新しい API では cancel_at(終わる日時)だけが入ることもあるので、両方を見る"""
    cancel_at = obj.get("cancel_at")
    return obj.get("cancel_at_period_end") is True or (
        isinstance(cancel_at, int) and not isinstance(cancel_at, bool) and cancel_at > 0
    )


def read_subscription_change(event: dict) -> SubscriptionChange | None:
    """あつかう種類の通知なら SubscriptionChange、それ以外は None(受けとるだけで何もしない)"""
    event_type = event.get("type")
    if event_type not in HANDLED_EVENT_TYPES:
        return None
    obj = (event.get("data") or {}).get("object") or {}
    metadata = obj.get("metadata") or {}

    if event_type == "checkout.session.completed":
        household = _household_id(obj.get("client_reference_id")) or _household_id(metadata.get("household_id"))
        return SubscriptionChange(
            event_id=event["id"],
            event_type=event_type,
            household_id=household,
            customer_id=_text(obj.get("customer")),
            subscription_id=_text(obj.get("subscription")),
            price_id=None,
            status="active" if obj.get("payment_status") == "paid" else _text(obj.get("status")),
        )

    items = ((obj.get("items") or {}).get("data")) or []
    item = items[0] if items and isinstance(items[0], dict) else {}
    price = item.get("price") or {}
    status = "canceled" if event_type == "customer.subscription.deleted" else _text(obj.get("status"))
    return SubscriptionChange(
        event_id=event["id"],
        event_type=event_type,
        household_id=_household_id(metadata.get("household_id")),
        customer_id=_text(obj.get("customer")),
        subscription_id=_text(obj.get("id")),
        price_id=_text(price.get("id")),
        status=status,
        current_period_end=_period_end(obj, item),
        cancel_at_period_end=_cancel_scheduled(obj),
    )
