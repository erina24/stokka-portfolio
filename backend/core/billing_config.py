"""決済(Stripe)の設定を読む(#40)

- 鍵は環境変数 STRIPE_SECRET_KEY・STRIPE_WEBHOOK_SECRET から読む
  - 本物の値はルートの .env だけに入れる(コミットしない・チャットに貼らない)。.env.example は名前だけ
- 鍵がなくてもアプリは起動する。鍵がないときは None を返し、決済の API は「今は使えない」と返す
  (えなさんの決まり④:鍵がなくても起動・テストが通る)
- MVP はテストモードだけ。本番の鍵(sk_live_)は受けつけない
- 鍵の値は、エラーの文・ログ・repr に出さない(えなさんの決まり⑤)
"""

import os
from dataclasses import dataclass, field

SECRET_KEY_ENV = "STRIPE_SECRET_KEY"
WEBHOOK_SECRET_ENV = "STRIPE_WEBHOOK_SECRET"
TEST_KEY_PREFIX = "sk_test_"
LIVE_KEY_PREFIX = "sk_live_"


@dataclass(frozen=True)
class BillingConfig:
    """決済の設定。repr に鍵の値を出さない"""

    secret_key: str = field(repr=False)
    webhook_secret: str | None = field(default=None, repr=False)

    @property
    def webhook_enabled(self) -> bool:
        """Stripe からの通知(webhook)の署名を確かめられるか"""
        return self.webhook_secret is not None


def _read(name: str) -> str | None:
    value = os.getenv(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def get_billing_config() -> BillingConfig | None:
    """決済の設定を返す。鍵が入っていなければ None(決済は使えない)"""
    secret_key = _read(SECRET_KEY_ENV)
    if secret_key is None:
        return None
    if secret_key.startswith(LIVE_KEY_PREFIX):
        raise RuntimeError(f"{SECRET_KEY_ENV} には、テストモードの鍵だけを使ってください")
    if not secret_key.startswith(TEST_KEY_PREFIX):
        raise RuntimeError(f"{SECRET_KEY_ENV} の形が正しくありません。テストモードの鍵を入れてください")
    return BillingConfig(secret_key=secret_key, webhook_secret=_read(WEBHOOK_SECRET_ENV))
