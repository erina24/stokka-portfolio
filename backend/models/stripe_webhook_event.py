"""stripe_webhook_events(Stripe の通知を受けとった記録)DB設計 4-10f。

Stripe は同じ通知を2回以上送ることがある(返事が遅れたとき など)。
通知 ID(evt_...)を UNIQUE にして、同じ通知でプランを2回変えないようにする(11/30 決定・v0.8)。
"""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Identity, String, func
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class StripeWebhookEvent(TimestampMixin, Base):
    """1つの通知=1行。家庭への外部キーは持たない(家庭が消えても、処理した通知は残す)。"""

    __tablename__ = "stripe_webhook_events"
    __table_args__ = (CheckConstraint("stripe_event_id <> '' AND event_type <> ''", name="not_empty"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # Stripe の通知 ID(evt_...)。UNIQUE
    stripe_event_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    # 通知の種類(例:checkout.session.completed・customer.subscription.deleted)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    # 受けとった日時
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # 処理が終わった日時。NULL=まだ終わっていない(とちゅうで失敗したときも NULL のまま。Stripe の再送で処理し直せる)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
