"""共通エラーの形(API設計 10章)

失敗したときは、いつもこの形で返す:
    {"error": {"code": "...", "message": "...", "details": [{"field": "...", "message": "..."}]}}

- FastAPI の入力チェックのエラー(422)も、同じ形(VALIDATION_ERROR)に直す
- 思わぬエラー(DB につながらない・SQL のエラーなど)は 500 INTERNAL_SERVER_ERROR にする。
  中の情報(SQL・接続先・パスワード・エラーの文)は返さない(PR #53 えなさんの指摘・#30 とそろえる)
- トークン・秘密鍵・個人情報はログに出さない
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


logger = logging.getLogger(__name__)

INTERNAL_SERVER_ERROR_MESSAGE = "うまくいきませんでした。時間をおいて、もう一度お試しください"


class ApiException(Exception):
    """画面で見分けられる code と、利用者向けの message を持つエラー"""

    def __init__(self, status_code: int, code: str, message: str, details: list[dict] | None = None):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or []


def _body(code: str, message: str, details: list[dict]) -> dict:
    return {"error": {"code": code, "message": message, "details": details}}


def register_error_handlers(app: FastAPI) -> None:
    """main.py で1回だけ呼ぶ(ゆりさんの在庫 API とも共通で使う想定)"""

    @app.exception_handler(ApiException)
    async def _api_exception(_: Request, exc: ApiException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            # loc は ("body", "members", 1, "age_group") のような形 → "members[1].age_group" にする
            {"field": _to_path(err.get("loc", ())), "message": "入力内容を確認してください"}
            for err in exc.errors()
        ]
        return JSONResponse(status_code=422, content=_body("VALIDATION_ERROR", "入力内容を確認してください", details))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        # 返すのは決まった文だけ。ログにもエラーの「種類」だけを出す(エラーの文には SQL や個人情報が入ることがある)
        logger.error("想定外のエラー: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500, content=_body("INTERNAL_SERVER_ERROR", INTERNAL_SERVER_ERROR_MESSAGE, [])
        )


def _to_path(loc: tuple) -> str:
    # いちばん前の1つが「どこから来たか」(body・query など)のときだけけずる
    # (全部の場所でけずると、項目の名前がたまたま path などのときに消えてしまう。PR #43 の指摘)
    parts = list(loc)
    if parts and parts[0] in ("body", "query", "path", "header", "cookie"):
        parts = parts[1:]
    path = ""
    for p in parts:
        path += f"[{p}]" if isinstance(p, int) else (f".{p}" if path else str(p))
    return path
