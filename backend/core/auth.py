"""Firebase の ID トークンを確かめる共通のしくみ(API設計 1-1)

- 画面は「Authorization: Bearer <ID トークン>」を付けて API を呼ぶ
- ここでトークンが本物か確かめて、Firebase のユーザー ID(uid)を取り出す
- トークンがない・偽物・期限切れ → 401 UNAUTHORIZED
- Firebase 側につながらない(鍵を取りに行けない・使えない)→ 503 AUTH_SERVICE_UNAVAILABLE
  (ログインし直してもなおらないので、401 と分ける。PR #43 のえなさん・ゆりさんの指摘)
- ぱんさんの login-check(11/10)の main.py をもとにしています

環境変数:
- FIREBASE_PROJECT_ID          : Firebase のプロジェクト ID(エミュレーターは demo-rolling-stock)
- FIREBASE_AUTH_EMULATOR_HOST  : これがあると、練習用の環境(エミュレーター)を使う(鍵はいらない)

本物の Firebase のトークンは、Google が公開している鍵(証明書)で確かめる(12/8・#23)。
firebase-admin の verify_id_token は、本物のときにサービスアカウントの秘密鍵を求めるため、
秘密鍵をチームにくばらずに済むように、google-auth の verify_firebase_token を使う。
確かめること:署名・期限(exp)・宛先(aud = プロジェクト ID)・発行元(iss)・ユーザー ID(sub)
"""

import os
from dataclasses import dataclass

import cachecontrol
import firebase_admin
import requests
from fastapi import Header
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions
from google.auth import exceptions as google_auth_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from core.errors import ApiException

PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID", "demo-rolling-stock")

# アプリを2回作らないようにする
if not firebase_admin._apps:
    firebase_admin.initialize_app(options={"projectId": PROJECT_ID})

# Google の公開の鍵は、決められた時間だけ使い回す(毎回取りに行かない)
_cert_request = google_requests.Request(session=cachecontrol.CacheControl(requests.Session()))


@dataclass(frozen=True)
class CurrentUser:
    uid: str
    email: str | None


def _unauthorized() -> ApiException:
    return ApiException(401, "UNAUTHORIZED", "ログインし直してください")


def _service_unavailable() -> ApiException:
    return ApiException(503, "AUTH_SERVICE_UNAVAILABLE", "ログインの確認ができません。少し待ってからもう一度お試しください")


def verify_token(token: str) -> dict:
    """トークンを確かめる。テストでは、この関数を差しかえる(モック)"""
    if os.getenv("FIREBASE_AUTH_EMULATOR_HOST"):
        # 練習用の環境(エミュレーター)は、今までどおり firebase-admin で確かめる
        return firebase_auth.verify_id_token(token)
    return verify_firebase_token(token)


def verify_firebase_token(token: str) -> dict:
    """本物の Firebase のトークンを、公開の鍵で確かめる(秘密鍵はいらない)"""
    claims = google_id_token.verify_firebase_token(token, _cert_request, audience=PROJECT_ID)
    if not claims or claims.get("iss") != f"https://securetoken.google.com/{PROJECT_ID}":
        raise ValueError("invalid issuer")
    uid = claims.get("sub")
    if not isinstance(uid, str) or not uid or len(uid) > 128:
        raise ValueError("invalid subject")
    # firebase-admin と同じく uid を入れて返す(呼ぶ側はそのまま使える)
    return {**claims, "uid": uid}


def get_current_user(authorization: str = Header(default="")) -> CurrentUser:
    """ログインが必要な API で Depends(get_current_user) と書いて使う"""
    if not authorization.startswith("Bearer "):
        raise _unauthorized()
    try:
        decoded = verify_token(authorization.removeprefix("Bearer ").strip())
    except (
        firebase_auth.CertificateFetchError,
        firebase_exceptions.UnavailableError,
        google_auth_exceptions.TransportError,
    ):
        # Firebase 側の通信の問題(トークンは悪くないかもしれない)→ 503
        raise _service_unavailable() from None
    except Exception:  # 偽物・期限切れ・形がおかしい など(中身はログに出さない)
        raise _unauthorized() from None
    return CurrentUser(uid=decoded["uid"], email=decoded.get("email"))
