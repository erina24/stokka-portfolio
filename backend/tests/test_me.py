"""ログインと家庭の初期登録 API(routers/me.py)のテスト(正常・異常・モック)

- 実行:backend フォルダで  python -m unittest discover -s tests -v
- 「ほかの家庭のデータは 404」は、在庫 API(ゆりさん #19)ができてから一緒にテストする
"""

import os
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import auth
from core.errors import register_error_handlers

# database.py は import したときに DATABASE_URL を読む(なければエラー)。
# このテストは DB につながない(InMemory に差しかえる)ので、読みこむ間だけダミーを入れる。
# すでに DATABASE_URL があるとき(CI など)はそのまま使う。終わったら元にもどす。
_DUMMY_DATABASE_URL = "postgresql://unused@localhost:5432/unused"
with mock.patch.dict(os.environ, {"DATABASE_URL": os.environ.get("DATABASE_URL") or _DUMMY_DATABASE_URL}):
    from routers import me
from services.account_repository import InMemoryAccountRepository  # noqa: E402


def fake_verify(token: str) -> dict:
    # モック:トークン "token-tanaka" → 田中家、"token-suzuki" → 鈴木家。それ以外は偽物
    users = {"token-tanaka": "uid-tanaka", "token-suzuki": "uid-suzuki"}
    if token not in users:
        raise ValueError("invalid token")
    return {"uid": users[token], "email": f"{users[token]}@example.com"}


def h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class MeTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(auth, "verify_token", fake_verify)
        patcher.start()
        self.addCleanup(patcher.stop)
        app = FastAPI()
        register_error_handlers(app)
        app.include_router(me.router)
        repo = InMemoryAccountRepository()  # テストごとに空の状態から始める
        app.dependency_overrides[me.get_account_repository] = lambda: repo
        self.client = TestClient(app)

    def test_初めてのbootstrapで家庭ができて201(self):
        res = self.client.post("/v1/me/bootstrap", headers=h("token-tanaka"))
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertIs(body["family_setup_complete"], False)
        self.assertIsInstance(body["household_id"], str)  # ID は文字列

    def test_2回目のbootstrapは200で家庭は増えない(self):
        first = self.client.post("/v1/me/bootstrap", headers=h("token-tanaka")).json()
        res = self.client.post("/v1/me/bootstrap", headers=h("token-tanaka"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["household_id"], first["household_id"])

    def test_ちがう人は別の家庭になる(self):
        a = self.client.post("/v1/me/bootstrap", headers=h("token-tanaka")).json()
        b = self.client.post("/v1/me/bootstrap", headers=h("token-suzuki")).json()
        self.assertNotEqual(a["household_id"], b["household_id"])

    def test_bootstrapのあとGET_meで200(self):
        self.client.post("/v1/me/bootstrap", headers=h("token-tanaka"))
        res = self.client.get("/v1/me", headers=h("token-tanaka"))
        self.assertEqual(res.status_code, 200)

    def test_トークンがないと401(self):
        res = self.client.get("/v1/me")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.json()["error"]["code"], "UNAUTHORIZED")

    def test_偽のトークンは401(self):
        res = self.client.post("/v1/me/bootstrap", headers=h("fake-token-123"))
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.json()["error"]["code"], "UNAUTHORIZED")

    def test_DBのエラーは500で中の情報を返さない(self):
        from sqlalchemy.exc import OperationalError

        class BrokenRepository(InMemoryAccountRepository):
            def find_by_uid(self, firebase_uid):
                raise OperationalError("SELECT * FROM users", {"uid": firebase_uid}, Exception("db is down"))

        app = FastAPI()
        register_error_handlers(app)
        app.include_router(me.router)
        app.dependency_overrides[me.get_account_repository] = lambda: BrokenRepository()
        client = TestClient(app, raise_server_exceptions=False)
        res = client.get("/v1/me", headers=h("token-tanaka"))
        self.assertEqual(res.status_code, 500)
        self.assertEqual(res.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
        for word in ("SELECT", "uid-tanaka", "db is down"):
            self.assertNotIn(word, res.text)

    def test_初期化の前のGET_meは404(self):
        res = self.client.get("/v1/me", headers=h("token-tanaka"))
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")


if __name__ == "__main__":
    unittest.main()
