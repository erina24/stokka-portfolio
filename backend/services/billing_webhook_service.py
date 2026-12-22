"""Stripe からの通知(webhook)で、家庭のプランと期限を更新する(#40・API設計 §8)

- 同じ通知が2回以上来ても、1回だけ処理する(stripe_webhook_events の stripe_event_id が UNIQUE・#123)
  - 処理がとちゅうで失敗したら、全部もとにもどす(processed_at も入らない)→ Stripe の再送で処理し直せる
- 家庭は metadata の household_id → 契約の ID → お客さんの ID の順で探す(支払いの画面を作るときに家庭の ID を入れている)
- プランは、通知の値段の ID(price_...)を plans.stripe_price_id で引いて決める(画面から送られた値は使わない)
- 有料の機能が使えるかは core/entitlement.py が current_period_end で決める(期限がないライトは使えない・12/3 決定)
  なので、ここでは期限の日時を必ず入れる

通知の種類ごとの動き:
- checkout.session.completed:お客さんと契約の ID を家庭に入れる(プランは、このあとの契約の通知で入れる)
- customer.subscription.created / updated:契約が有効(active・trialing)なら、プランと期限を入れる
  - 支払いが遅れている(past_due)ときは何もしない(期限が過ぎれば、判定で使えなくなる)
  - 止まった(canceled・unpaid・incomplete_expired)ときは無料にもどす
- customer.subscription.deleted:無料にもどす(解約しても期限までは使える。期限が来ると Stripe がこの通知を送る)
- 解約が決まっているか(cancel_at_period_end)も、契約が有効な通知のたびに入れる(取り消したら false にもどる・#40)
- いまの契約とちがう契約の通知(前の契約の通知が遅れて来たときなど)は、家庭を変えない
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from core.billing_webhook import SubscriptionChange, read_subscription_change
from models import Household, Plan, StripeWebhookEvent

FREE_PLAN_CODE = "free"
ACTIVE_STATUSES = {"active", "trialing"}
ENDED_STATUSES = {"canceled", "unpaid", "incomplete_expired"}


def _find_household(db: Session, change: SubscriptionChange) -> Household | None:
    """家庭を探して、行をロックする(同じ家庭の通知が同時に来ても順番に処理する)"""
    conditions = []
    if change.household_id is not None:
        conditions.append(Household.id == change.household_id)
    if change.subscription_id:
        conditions.append(Household.stripe_subscription_id == change.subscription_id)
    if change.customer_id:
        conditions.append(Household.stripe_customer_id == change.customer_id)
    for condition in conditions:
        household = db.scalars(select(Household).where(condition).with_for_update()).first()
        if household is not None:
            return household
    return None


def _set_free(household: Household) -> None:
    household.plan_code = FREE_PLAN_CODE
    household.current_period_end = None
    household.cancel_at_period_end = False
    # 終わった契約の番号も消す。残すと、もう一度申しこんだときの新しい契約の通知を
    # 「前の契約の通知」とまちがえて飛ばしてしまう(#100 ぱんさんの指摘①)。履歴は Stripe に残る
    household.stripe_subscription_id = None


def _apply(db: Session, household: Household, change: SubscriptionChange) -> str:
    """家庭を更新する。返すのは、何をしたか(テストとログ用・鍵や支払いの情報は入れない)"""
    if change.event_type == "checkout.session.completed":
        household.stripe_customer_id = change.customer_id or household.stripe_customer_id
        household.stripe_subscription_id = change.subscription_id or household.stripe_subscription_id
        return "linked"

    # 前の契約の通知が遅れて来たときは、いまの契約を変えない
    current = household.stripe_subscription_id
    if current and change.subscription_id and current != change.subscription_id:
        return "other_subscription"

    if change.event_type == "customer.subscription.deleted" or change.status in ENDED_STATUSES:
        _set_free(household)
        return "ended"
    if change.status not in ACTIVE_STATUSES:
        return "unchanged"

    plan = db.scalars(select(Plan).where(Plan.stripe_price_id == change.price_id)).first()
    if plan is None or change.current_period_end is None:
        # 知らない値段・期限がない通知では、有料にしない(期限がないライトは使えないため)
        return "unknown_price_or_period"
    household.plan_code = plan.code
    household.current_period_end = change.current_period_end
    household.cancel_at_period_end = change.cancel_at_period_end
    household.stripe_customer_id = change.customer_id or household.stripe_customer_id
    household.stripe_subscription_id = change.subscription_id or household.stripe_subscription_id
    return "activated"


def handle_event(db: Session, event: dict, change: SubscriptionChange | None) -> str:
    """通知1つを処理して commit する。とちゅうで失敗したら rollback して、例外をそのまま上げる"""
    try:
        # 1. 通知の記録を作る(もうあれば何もしない)→ ロックして、処理ずみか確かめる
        db.execute(
            insert(StripeWebhookEvent)
            .values(stripe_event_id=event["id"], event_type=event["type"])
            .on_conflict_do_nothing(index_elements=["stripe_event_id"])
        )
        record = db.scalars(
            select(StripeWebhookEvent)
            .where(StripeWebhookEvent.stripe_event_id == event["id"])
            .with_for_update()
        ).one()
        if record.processed_at is not None:
            db.rollback()
            return "duplicate"

        # 2. あつかう通知なら、家庭を更新する
        if change is None:
            result = "ignored"
        else:
            household = _find_household(db, change)
            result = "unknown_household" if household is None else _apply(db, household, change)

        # 3. 処理ずみにして、まとめて保存する
        record.processed_at = datetime.now(UTC)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def apply_checkout_result(db: Session, household_id: int, session: dict) -> str:
    """支払いの画面のあとに、アプリから Stripe に聞いた結果で家庭を更新する(12/5 講師のアドバイス)

    - session は Stripe の Checkout Session(subscription を expand した物)。呼ぶ側で、
      この家庭の session か(client_reference_id)を確かめてから渡す
    - webhook と同じ決まり(_apply)で更新するので、どちらが先に来ても結果は同じ
    """
    try:
        household = db.scalars(select(Household).where(Household.id == household_id).with_for_update()).first()
        if household is None:
            db.rollback()
            return "unknown_household"
        subscription = session.get("subscription")
        subscription_id = subscription.get("id") if isinstance(subscription, dict) else subscription
        # 1. お客さんと契約の番号を入れる(webhook の「支払い完了」と同じ)
        link = SubscriptionChange(
            event_id="sync",
            event_type="checkout.session.completed",
            household_id=household_id,
            customer_id=session.get("customer") if isinstance(session.get("customer"), str) else None,
            subscription_id=subscription_id if isinstance(subscription_id, str) else None,
            price_id=None,
            status=None,
        )
        result = _apply(db, household, link)
        # 2. 契約の中身(値段・状態・期限)でプランを入れる(webhook の「契約ができた」と同じ)
        if isinstance(subscription, dict):
            change = read_subscription_change(
                {"id": "sync", "type": "customer.subscription.updated", "data": {"object": subscription}}
            )
            if change is not None:
                result = _apply(db, household, change)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def apply_subscription_result(db: Session, household_id: int, subscription: dict) -> str:
    """カスタマーポータルから戻ったときに、アプリから Stripe に聞いた契約の中身で家庭を更新する(#40・12/15)

    - 手元では Stripe の通知(webhook)が届かないので、支払いのときの …/sync と同じく、アプリから聞きにいく
    - subscription は Stripe の契約(Subscription)。この家庭の契約でなければ、_apply が何も変えない
    - webhook と同じ決まり(_apply)で更新するので、どちらが先に来ても結果は同じ
    """
    try:
        household = db.scalars(select(Household).where(Household.id == household_id).with_for_update()).first()
        if household is None:
            db.rollback()
            return "unknown_household"
        change = read_subscription_change(
            {"id": "sync", "type": "customer.subscription.updated", "data": {"object": subscription}}
        )
        result = "unchanged" if change is None or change.subscription_id is None else _apply(db, household, change)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
