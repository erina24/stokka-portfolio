"""CORS(ほかの場所の画面から、この API を呼んでいいか)の設定

- 11/19 の決定:画面(ブラウザ)から FastAPI を直接呼ぶ。だから、画面の URL を「入っていい人リスト」に入れる
- 許す画面の URL は環境変数 CORS_ALLOW_ORIGINS から読む(カンマ区切りで複数OK)
  - 何も入れなければ http://localhost:3002(Docker の画面の URL)だけ
  - 本番では、本番の画面の URL だけを入れる
- "*"(だれでも OK)は、わるいサイトからも呼べてしまうので、エラーで止める
- トークンは Authorization ヘッダーで送るので、Cookie は使わない(allow_credentials=False)

main.py での使い方(main.py はえなさんのファイルなので、つなぐ1行はえなさんと相談):
    from core.cors import register_cors
    register_cors(app)
"""

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

DEFAULT_ALLOW_ORIGINS = "http://localhost:3002"
ALLOW_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
ALLOW_HEADERS = ["Authorization", "Content-Type"]


def get_allow_origins(value: str | None = None) -> list[str]:
    """許す画面の URL の一覧を作る。value を渡さなければ環境変数から読む"""
    raw = os.getenv("CORS_ALLOW_ORIGINS", DEFAULT_ALLOW_ORIGINS) if value is None else value
    origins = [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]
    if not origins:
        raise ValueError("CORS_ALLOW_ORIGINS に、許す画面の URL を1つ以上入れてください")
    if "*" in origins:
        raise ValueError("CORS_ALLOW_ORIGINS に * は使えません。画面の URL だけを入れてください")
    return origins


def register_cors(app: FastAPI, origins: list[str] | None = None) -> None:
    """main.py で1回だけ呼ぶ。テストでは origins を直接渡せる"""
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins if origins is not None else get_allow_origins(),
        allow_credentials=False,
        allow_methods=ALLOW_METHODS,
        allow_headers=ALLOW_HEADERS,
    )
