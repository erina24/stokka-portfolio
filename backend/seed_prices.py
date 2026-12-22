"""Stripe の値段の ID(price_…)を、環境変数から plans.stripe_price_id に入れる(#40・12/3 決定・12/5 ぱんさんと分担)

- price ID はテストと本番で値がちがうので、マイグレーションには入れず、.env → seed で入れる(DB設計 4-10b)
  - STRIPE_PRICE_ID_LIGHT=ライト/STRIPE_PRICE_ID_FAMILY=ファミリー(今は売らないので空でよい)
- 空の環境変数は飛ばす(DB の値はそのまま)。形がおかしいときは止める(値そのものはエラーの文に出さない)
- 何回動かしても同じ中身になる
- 入れる順番:seed のあとで支払いを試す(price ID がないと、通知が「知らない値段」で終わるため・#100 ぱんさん)
"""

import os
import re
from collections.abc import Mapping

from sqlalchemy import text

PRICE_ENV = {"light": "STRIPE_PRICE_ID_LIGHT", "family": "STRIPE_PRICE_ID_FAMILY"}
PRICE_ID_PATTERN = re.compile(r"price_[A-Za-z0-9]{1,250}")


def read_price_ids(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """{プランの code: price ID} を返す。空のものは入れない"""
    price_ids: dict[str, str] = {}
    for code, name in PRICE_ENV.items():
        value = (environ.get(name) or "").strip()
        if not value:
            continue
        if not PRICE_ID_PATTERN.fullmatch(value):
            raise ValueError(f"{name} は Stripe の値段の ID(price で始まる文字)にしてください")
        price_ids[code] = value
    if len(set(price_ids.values())) != len(price_ids):
        raise ValueError("ちがうプランに同じ price ID は入れられません")
    return price_ids


def update_price_ids(session, price_ids: Mapping[str, str]) -> int:
    """plans.stripe_price_id を上書きする。直した行の数を返す"""
    count = 0
    for code, price_id in price_ids.items():
        result = session.execute(
            text("UPDATE plans SET stripe_price_id = :price_id, updated_at = now() WHERE code = :code"),
            {"price_id": price_id, "code": code},
        )
        count += result.rowcount
    return count
