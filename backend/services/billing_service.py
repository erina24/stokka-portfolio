"""決済の API の中身(GET /v1/billing/plans・GET /v1/billing/subscription・POST /v1/billing/checkout-sessions・
POST /v1/billing/portal-sessions)

- 値段とプランは DB の plans から読む(画面から送られた値段は使わない・API設計 §8)
- プラン選択の画面には 無料・ライト の2つだけ出す(12/2 ひとみ:ファミリーは今後の展開・画面で1行だけ)
- 支払いの画面(Stripe Checkout)には、家庭の ID を client_reference_id と metadata に入れる
  → 支払いのあとの通知(webhook・core/billing_webhook.py)で、どの家庭かを見分ける
- 鍵・Stripe のエラーの中身は、エラーの文やログに出さない(えなさんの決まり⑤)

【Claude が足した案の部分(まだチームで決まっていない)】
- 支払いのあとに戻る画面の URL は、環境変数 APP_BASE_URL(例:http://localhost:3002)+ /plans/success・/plans/cancel(#103 の画面)
- すでに有料プランが使える家庭が、もう一度申しこもうとしたら 409 ALREADY_SUBSCRIBED
- エラーの code:BILLING_NOT_CONFIGURED(503)・PLAN_NOT_AVAILABLE(422)・BILLING_SERVICE_UNAVAILABLE(502)
- 解約(12/14〜15 ひとみ・#40):Stripe のカスタマーポータルの「解約」の画面にいきなり入る(ディープリンク)。
  解約を確定すると、自動で APP_BASE_URL + /plans?from=portal に戻る(ポータルに「戻る」のリンクが出ないため・12/15)
  - 解約できる契約がない家庭は 409 NO_BILLING_ACCOUNT/もう解約が決まっている家庭は 409 ALREADY_CANCELING
- 戻ったら、画面が POST /v1/billing/subscription/sync を呼び、Stripe に契約の中身を聞いて反映する
  (手元では webhook が届かないため。支払いのときの …/sync と同じ考え方)
- 解約の取り消しは、ポータルを通さず POST /v1/billing/subscription/resume で、アプリから Stripe に頼む
"""

import os
import re
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from urllib.parse import urlsplit

import stripe
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.billing_config import BillingConfig, get_billing_config
from core.entitlement import FREE_PLAN_CODE
from core.errors import ApiException
from models import Household, Plan
from schemas.billing import CheckoutResponse, PlanOut, PlansResponse, PortalResponse, SubscriptionResponse
from services.billing_webhook_service import apply_checkout_result, apply_subscription_result
from services.entitlement_service import get_entitlement

# プラン選択の画面に出すプラン(12/2 決定)
SHOWN_PLAN_CODES = ("free", "light")
APP_BASE_URL_ENV = "APP_BASE_URL"
NOT_CONFIGURED_MESSAGE = "今は支払いができません。時間をおいて、もう一度お試しください"


def _safe_billing_config() -> BillingConfig | None:
    # 鍵の形がおかしいときも「支払いできない」にする(鍵の値は出さない)
    try:
        return get_billing_config()
    except RuntimeError:
        return None


def get_app_base_url() -> str | None:
    """支払いのあとに戻る画面の土台の URL。http(s)://ホスト[:ポート] の形だけ受けつける(なければ None)"""
    value = (os.getenv(APP_BASE_URL_ENV) or "").strip().rstrip("/")
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.path or parts.query or parts.fragment:
        return None
    return value


def _create_stripe_session(config: BillingConfig, params: dict) -> object:
    """Stripe に支払いの画面を作ってもらう(テストでは差しかえる)"""
    return stripe.checkout.Session.create(api_key=config.secret_key, **params)


def _create_stripe_portal_session(config: BillingConfig, params: dict) -> object:
    """Stripe にカスタマーポータル(契約の管理・解約の画面)を作ってもらう(テストでは差しかえる)"""
    return stripe.billing_portal.Session.create(api_key=config.secret_key, **params)


def _modify_stripe_subscription(config: BillingConfig, subscription_id: str, params: dict) -> dict:
    """契約を変える(解約の取り消し)。テストでは差しかえる"""
    subscription = stripe.Subscription.modify(subscription_id, api_key=config.secret_key, **params)
    return subscription.to_dict() if hasattr(subscription, "to_dict") else dict(subscription)


def _retrieve_stripe_subscription(config: BillingConfig, subscription_id: str) -> dict:
    """契約の中身を Stripe に聞く(テストでは差しかえる)"""
    subscription = stripe.Subscription.retrieve(subscription_id, api_key=config.secret_key)
    return subscription.to_dict() if hasattr(subscription, "to_dict") else dict(subscription)


# Stripe の Checkout Session の ID の形(cs_test_… など)。ほかの形は Stripe に送らない
_SESSION_ID = re.compile(r"cs_[A-Za-z0-9_]{1,250}")


def _retrieve_stripe_session(config: BillingConfig, session_id: str) -> dict:
    """支払いの画面の結果を Stripe に聞く。契約(subscription)の中身も一緒にもらう(テストでは差しかえる)"""
    session = stripe.checkout.Session.retrieve(session_id, api_key=config.secret_key, expand=["subscription"])
    return session.to_dict() if hasattr(session, "to_dict") else dict(session)


class BillingService:
    def __init__(
        self,
        db: Session,
        *,
        config_reader: Callable[[], BillingConfig | None] = _safe_billing_config,
        base_url_reader: Callable[[], str | None] = get_app_base_url,
        create_session: Callable[[BillingConfig, dict], object] = _create_stripe_session,
        retrieve_session: Callable[[BillingConfig, str], dict] = _retrieve_stripe_session,
        create_portal_session: Callable[[BillingConfig, dict], object] = _create_stripe_portal_session,
        retrieve_subscription: Callable[[BillingConfig, str], dict] = _retrieve_stripe_subscription,
        modify_subscription: Callable[[BillingConfig, str, dict], dict] = _modify_stripe_subscription,
    ) -> None:
        self.db = db
        self._config_reader = config_reader
        self._base_url_reader = base_url_reader
        self._create_session = create_session
        self._retrieve_session = retrieve_session
        self._create_portal_session = create_portal_session
        self._retrieve_subscription = retrieve_subscription
        self._modify_subscription = modify_subscription

    def list_plans(self) -> PlansResponse:
        config = self._config_reader()
        statement = select(Plan).where(Plan.code.in_(SHOWN_PLAN_CODES)).order_by(Plan.sort_order, Plan.code)
        return PlansResponse(
            plans=[
                PlanOut(
                    code=plan.code,
                    name=plan.name,
                    monthly_price_yen=plan.monthly_price_yen,
                    monthly_photo_limit=plan.monthly_photo_limit,
                    monthly_recipe_limit=plan.monthly_recipe_limit,
                    can_checkout=(
                        plan.code != FREE_PLAN_CODE and plan.stripe_price_id is not None and config is not None
                    ),
                )
                for plan in self.db.scalars(statement)
            ]
        )

    def get_subscription(self, household_id: int, now: datetime | None = None) -> SubscriptionResponse:
        result = get_entitlement(self.db, household_id, now=now)
        household = self.db.get(Household, household_id)
        # 解約が決まっていても、有料プランが使えるあいだ(期限の日時があるとき)だけ true にする
        canceling = bool(household and household.cancel_at_period_end and result.current_period_end is not None)
        return SubscriptionResponse(**asdict(result), cancel_at_period_end=canceling)

    def create_checkout_session(self, household_id: int, plan_code: str) -> CheckoutResponse:
        # 1. 申しこめるプランか(無料・ファミリー・知らない code は受けつけない)
        plan = self.db.get(Plan, plan_code)
        if plan is None or plan.code not in SHOWN_PLAN_CODES or plan.code == FREE_PLAN_CODE:
            raise ApiException(422, "PLAN_NOT_AVAILABLE", "このプランは申しこめません")

        # 2. 支払いの準備ができているか(鍵・Stripe の値段・戻る画面の URL)
        config = self._config_reader()
        base_url = self._base_url_reader()
        if config is None or plan.stripe_price_id is None or base_url is None:
            raise ApiException(503, "BILLING_NOT_CONFIGURED", NOT_CONFIGURED_MESSAGE)

        # 3. すでに有料プランが使える家庭は、二重に申しこませない
        if get_entitlement(self.db, household_id).plan_code != FREE_PLAN_CODE:
            raise ApiException(409, "ALREADY_SUBSCRIBED", "すでに有料プランを使っています")

        household = self.db.get(Household, household_id)
        household_ref = str(household_id)
        params: dict = {
            "mode": "subscription",
            "line_items": [{"price": plan.stripe_price_id, "quantity": 1}],
            # 支払いのあとの通知で、どの家庭かを見分けるため(core/billing_webhook.py が読む)
            "client_reference_id": household_ref,
            "metadata": {"household_id": household_ref},
            "subscription_data": {"metadata": {"household_id": household_ref}},
            # {CHECKOUT_SESSION_ID} は Stripe が本物の ID に入れかえる
            "success_url": f"{base_url}/plans/success?session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{base_url}/plans/cancel",
        }
        if household is not None and household.stripe_customer_id:
            # 前に支払ったことがある家庭は、同じ Stripe のお客さんにする
            params["customer"] = household.stripe_customer_id

        # 4. Stripe に支払いの画面を作ってもらう(エラーの中身は出さない)
        try:
            session = self._create_session(config, params)
        except stripe.StripeError:
            raise ApiException(502, "BILLING_SERVICE_UNAVAILABLE", NOT_CONFIGURED_MESSAGE) from None
        url = getattr(session, "url", None)
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ApiException(502, "BILLING_SERVICE_UNAVAILABLE", NOT_CONFIGURED_MESSAGE)
        return CheckoutResponse(checkout_url=url)

    def create_portal_session(self, household_id: int) -> PortalResponse:
        """解約の画面(Stripe のカスタマーポータルの解約の流れ)を作って、URL を返す(12/14〜15・#40)

        - どのお客さん・契約かは、家庭に保存した番号で決める(画面からは何も受けとらない)
        - 解約のしかた(期限の日に終わる)は、Stripe のダッシュボードのポータルの設定で決める
        """
        # 1. 支払いの準備ができているか(鍵・戻る画面の URL)
        config = self._config_reader()
        base_url = self._base_url_reader()
        if config is None or base_url is None:
            raise ApiException(503, "BILLING_NOT_CONFIGURED", NOT_CONFIGURED_MESSAGE)

        # 2. 解約できる契約があるか・もう解約が決まっていないか
        household = self.db.get(Household, household_id)
        if household is None or not household.stripe_customer_id or not household.stripe_subscription_id:
            raise ApiException(409, "NO_BILLING_ACCOUNT", "解約できる有料プランがありません")
        if household.cancel_at_period_end:
            raise ApiException(409, "ALREADY_CANCELING", "もう解約の手続きがすんでいます")

        # 3. Stripe に「解約」の画面を作ってもらう(エラーの中身は出さない)
        # 解約を確定したら自動で戻り、画面が契約の中身を聞き直す(?from=portal → POST /v1/billing/subscription/sync)
        return_url = f"{base_url}/plans?from=portal"
        params = {
            "customer": household.stripe_customer_id,
            "return_url": return_url,
            "flow_data": {
                "type": "subscription_cancel",
                "subscription_cancel": {"subscription": household.stripe_subscription_id},
                "after_completion": {"type": "redirect", "redirect": {"return_url": return_url}},
            },
        }
        try:
            session = self._create_portal_session(config, params)
        except stripe.StripeError:
            raise ApiException(502, "BILLING_SERVICE_UNAVAILABLE", NOT_CONFIGURED_MESSAGE) from None
        url = getattr(session, "url", None)
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ApiException(502, "BILLING_SERVICE_UNAVAILABLE", NOT_CONFIGURED_MESSAGE)
        return PortalResponse(portal_url=url)

    def resume_subscription(self, household_id: int) -> SubscriptionResponse:
        """解約を取り消す(期限の日のあとも続ける)。Stripe に頼んで、結果を家庭に反映する(#40・12/15)

        - 解約が決まっていない家庭は 409 NOT_CANCELING(取り消す物がない)
        - Stripe の新しい API では、解約の日時(cancel_at)だけが入っていることがあるので、それも消す
        """
        config = self._config_reader()
        if config is None:
            raise ApiException(503, "BILLING_NOT_CONFIGURED", NOT_CONFIGURED_MESSAGE)
        household = self.db.get(Household, household_id)
        subscription_id = household.stripe_subscription_id if household is not None else None
        if not subscription_id or not household.cancel_at_period_end:
            raise ApiException(409, "NOT_CANCELING", "解約の手続きはされていません")
        try:
            current = self._retrieve_subscription(config, subscription_id)
            params = {"cancel_at_period_end": False} if current.get("cancel_at_period_end") else {"cancel_at": ""}
            subscription = self._modify_subscription(config, subscription_id, params)
        except stripe.StripeError:
            raise ApiException(502, "BILLING_SERVICE_UNAVAILABLE", NOT_CONFIGURED_MESSAGE) from None
        self.db.rollback()  # 上で読んだ家庭の行をはなしてから、ロックして更新する
        apply_subscription_result(self.db, household_id, subscription)
        return self.get_subscription(household_id)

    def sync_subscription(self, household_id: int) -> SubscriptionResponse:
        """カスタマーポータルから戻ったときに呼ぶ。Stripe に契約の中身を聞いて反映し、今の契約を返す(#40・12/15)

        - 契約がない家庭(一度も申しこんでいない・もう終わった)は、何も聞かずに今の状態を返す
        - Stripe に契約が見つからないときも、何も変えずに今の状態を返す(終わった契約は webhook で反映される)
        """
        config = self._config_reader()
        if config is None:
            raise ApiException(503, "BILLING_NOT_CONFIGURED", NOT_CONFIGURED_MESSAGE)
        household = self.db.get(Household, household_id)
        subscription_id = household.stripe_subscription_id if household is not None else None
        if not subscription_id:
            return self.get_subscription(household_id)
        try:
            subscription = self._retrieve_subscription(config, subscription_id)
        except stripe.InvalidRequestError:
            return self.get_subscription(household_id)
        except stripe.StripeError:
            raise ApiException(502, "BILLING_SERVICE_UNAVAILABLE", NOT_CONFIGURED_MESSAGE) from None
        self.db.rollback()  # 上で読んだ家庭の行をはなしてから、ロックして更新する
        apply_subscription_result(self.db, household_id, subscription)
        return self.get_subscription(household_id)

    def sync_checkout_session(self, household_id: int, session_id: str) -> SubscriptionResponse:
        """支払いのあとの画面から呼ぶ。Stripe に結果を聞いて、払っていれば家庭をライトにする(12/5 講師のアドバイス)

        - 支払いのあとの画面に来ただけでは「払った」にしない。Stripe の答えで決める(API設計 §8)
        - ほかの家庭の session は 404(あるかどうかもわからないようにする)
        - まだ払い終わっていなければ、何も変えずに今の状態を返す(webhook が届けば、そちらで反映される)
        """
        config = self._config_reader()
        if config is None:
            raise ApiException(503, "BILLING_NOT_CONFIGURED", NOT_CONFIGURED_MESSAGE)
        if not _SESSION_ID.fullmatch(session_id):
            raise ApiException(404, "CHECKOUT_SESSION_NOT_FOUND", "支払いの記録が見つかりませんでした")
        try:
            session = self._retrieve_session(config, session_id)
        except stripe.InvalidRequestError:
            raise ApiException(404, "CHECKOUT_SESSION_NOT_FOUND", "支払いの記録が見つかりませんでした") from None
        except stripe.StripeError:
            raise ApiException(502, "BILLING_SERVICE_UNAVAILABLE", NOT_CONFIGURED_MESSAGE) from None
        if session.get("client_reference_id") != str(household_id):
            raise ApiException(404, "CHECKOUT_SESSION_NOT_FOUND", "支払いの記録が見つかりませんでした")
        if session.get("status") == "complete" and session.get("payment_status") in ("paid", "no_payment_required"):
            apply_checkout_result(self.db, household_id, session)
        return self.get_subscription(household_id)
