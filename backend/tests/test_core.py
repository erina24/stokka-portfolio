"""共通エラー(core/errors.py)・トークンの確認(core/auth.py)・CORS(core/cors.py)のテスト(正常・異常・モック)

- Firebase には本当にはつながず、トークンを確かめる所を「モック(にせもの)」に差しかえる
- 実行:backend フォルダで  python -m unittest discover -s tests -v
- 必要なパッケージ:fastapi・httpx・firebase-admin
"""

import unittest
from unittest import mock

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions
from google.auth import exceptions as google_auth_exceptions
from pydantic import BaseModel

from core import auth
from core.auth import CurrentUser, get_current_user
from core.cors import get_allow_origins, register_cors
from core.errors import ApiException, register_error_handlers


def fake_verify(token: str) -> dict:
    # モック:"token-tanaka" だけ本物あつかい。それ以外は偽物
    if token != "token-tanaka":
        raise ValueError("invalid token")
    return {"uid": "uid-tanaka", "email": "tanaka@example.com"}


class Body(BaseModel):
    count: int


class PathBody(BaseModel):
    path: int  # 項目の名前が「path」でも消えないかを確かめる


def make_app() -> FastAPI:
    # テスト用の小さな API(本物の API の代わり)
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/me-test")
    def me_test(user: CurrentUser = Depends(get_current_user)) -> dict:
        return {"uid": user.uid}

    @app.get("/not-found-test")
    def not_found_test() -> dict:
        raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")

    @app.post("/validation-test")
    def validation_test(body: Body) -> dict:
        return {"count": body.count}

    @app.post("/path-name-test")
    def path_name_test(body: PathBody) -> dict:
        return {"path": body.path}

    return app


class CoreTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(auth, "verify_token", fake_verify)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(make_app())

    # ---- 正常 ----
    def test_本物のトークンならuidが取れる(self):
        res = self.client.get("/me-test", headers={"Authorization": "Bearer token-tanaka"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"uid": "uid-tanaka"})

    # ---- 異常(トークン) ----
    def test_トークンがないと401(self):
        res = self.client.get("/me-test")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.json()["error"]["code"], "UNAUTHORIZED")

    def test_Bearerがない形は401(self):
        res = self.client.get("/me-test", headers={"Authorization": "token-tanaka"})
        self.assertEqual(res.status_code, 401)

    def test_Firebaseの鍵を取りに行けないと503(self):
        def fail(token: str) -> dict:
            raise firebase_auth.CertificateFetchError("network", None)

        with mock.patch.object(auth, "verify_token", fail):
            res = self.client.get("/me-test", headers={"Authorization": "Bearer token-tanaka"})
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["error"]["code"], "AUTH_SERVICE_UNAVAILABLE")

    def test_Firebaseが使えないと503(self):
        def fail(token: str) -> dict:
            raise firebase_exceptions.UnavailableError("unavailable")

        with mock.patch.object(auth, "verify_token", fail):
            res = self.client.get("/me-test", headers={"Authorization": "Bearer token-tanaka"})
        self.assertEqual(res.status_code, 503)

    def test_Googleの公開の鍵を取りに行けないと503(self):
        def fail(token: str) -> dict:
            raise google_auth_exceptions.TransportError("network")

        with mock.patch.object(auth, "verify_token", fail):
            res = self.client.get("/me-test", headers={"Authorization": "Bearer token-tanaka"})
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["error"]["code"], "AUTH_SERVICE_UNAVAILABLE")

    def test_偽のトークンは401(self):
        res = self.client.get("/me-test", headers={"Authorization": "Bearer fake-token-123"})
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.json()["error"]["code"], "UNAUTHORIZED")

    # ---- 共通エラーの形 ----
    def test_ApiExceptionは共通の形で返る(self):
        res = self.client.get("/not-found-test")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(
            res.json(),
            {"error": {"code": "RESOURCE_NOT_FOUND", "message": "見つかりません", "details": []}},
        )

    def test_入力チェックのエラーは422_VALIDATION_ERROR(self):
        res = self.client.post("/validation-test", json={"count": "たくさん"})
        self.assertEqual(res.status_code, 422)
        error = res.json()["error"]
        self.assertEqual(error["code"], "VALIDATION_ERROR")
        self.assertEqual(error["details"][0]["field"], "count")

    def test_項目の名前がpathでも消えない(self):
        res = self.client.post("/path-name-test", json={"path": "たくさん"})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["error"]["details"][0]["field"], "path")


class UnexpectedErrorTests(unittest.TestCase):
    """思わぬエラーは 500 INTERNAL_SERVER_ERROR。中の情報は返さない(PR #53 えなさんの指摘①)"""

    def setUp(self) -> None:
        app = FastAPI()
        register_error_handlers(app)

        @app.get("/boom")
        def boom():
            # エラーの文に、返してはいけない物(SQL・パスワードのような文字)を入れておく
            raise RuntimeError("SELECT * FROM users; password=secret-for-test")

        # 500 のときにテストが止まらないように、サーバーのエラーを外に出さない設定にする
        self.client = TestClient(app, raise_server_exceptions=False)

    def test_思わぬエラーは500_INTERNAL_SERVER_ERROR(self):
        res = self.client.get("/boom")
        self.assertEqual(res.status_code, 500)
        error = res.json()["error"]
        self.assertEqual(error["code"], "INTERNAL_SERVER_ERROR")
        self.assertEqual(error["details"], [])

    def test_中の情報は返さない(self):
        res = self.client.get("/boom")
        for word in ("SELECT", "password", "secret-for-test", "RuntimeError"):
            self.assertNotIn(word, res.text)


class CorsTests(unittest.TestCase):
    """画面の URL だけを許すか(11/19 決定:ブラウザから FastAPI を直接呼ぶ)"""

    SCREEN = "http://localhost:3002"

    def setUp(self) -> None:
        app = FastAPI()
        register_cors(app, [self.SCREEN])

        @app.get("/ping")
        def ping() -> dict:
            return {"ok": True}

        self.client = TestClient(app)

    # ---- 正常 ----
    def test_許した画面からは呼べる(self):
        res = self.client.get("/ping", headers={"Origin": self.SCREEN})
        self.assertEqual(res.headers.get("access-control-allow-origin"), self.SCREEN)

    def test_事前の確認が通る(self):
        res = self.client.options(
            "/ping",
            headers={
                "Origin": self.SCREEN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("access-control-allow-origin"), self.SCREEN)

    def test_環境変数から複数の画面を読める(self):
        with mock.patch.dict("os.environ", {"CORS_ALLOW_ORIGINS": "http://a.example, http://b.example/"}):
            self.assertEqual(get_allow_origins(), ["http://a.example", "http://b.example"])

    # ---- 異常 ----
    def test_ほかのサイトからは許さない(self):
        res = self.client.get("/ping", headers={"Origin": "http://evil.example"})
        self.assertIsNone(res.headers.get("access-control-allow-origin"))

    def test_だれでもOKの星はエラー(self):
        with self.assertRaises(ValueError):
            get_allow_origins("*")

    def test_空っぽはエラー(self):
        with self.assertRaises(ValueError):
            get_allow_origins(" , ")


if __name__ == "__main__":
    unittest.main()


class VerifyTokenTests(unittest.TestCase):
    """本物の Firebase は公開の鍵で、練習用はエミュレーターで確かめる(秘密鍵はいらない)"""

    def claims(self, **changes) -> dict:
        base = {
            "iss": f"https://securetoken.google.com/{auth.PROJECT_ID}",
            "aud": auth.PROJECT_ID,
            "sub": "uid-real",
            "email": "real@example.com",
        }
        return {**base, **changes}

    def test_エミュレーターのときは今までどおりfirebase_adminで確かめる(self):
        with (
            mock.patch.dict("os.environ", {"FIREBASE_AUTH_EMULATOR_HOST": "auth-emulator:9099"}),
            mock.patch.object(auth.firebase_auth, "verify_id_token", return_value={"uid": "uid-emu"}) as emu,
            mock.patch.object(auth.google_id_token, "verify_firebase_token") as real,
        ):
            self.assertEqual(auth.verify_token("t")["uid"], "uid-emu")
        emu.assert_called_once_with("t")
        real.assert_not_called()

    def test_本物のときは公開の鍵で確かめてsubをuidにする(self):
        with (
            mock.patch.dict("os.environ", {"FIREBASE_AUTH_EMULATOR_HOST": ""}),
            mock.patch.object(auth.google_id_token, "verify_firebase_token", return_value=self.claims()) as real,
            mock.patch.object(auth.firebase_auth, "verify_id_token") as emu,
        ):
            decoded = auth.verify_token("t")
        self.assertEqual((decoded["uid"], decoded["email"]), ("uid-real", "real@example.com"))
        # 宛先(aud)はプロジェクト ID で確かめる
        self.assertEqual(real.call_args.kwargs["audience"], auth.PROJECT_ID)
        emu.assert_not_called()

    def test_発行元がちがうトークンははじく(self):
        wrong = self.claims(iss="https://securetoken.google.com/other-project")
        with (
            mock.patch.dict("os.environ", {"FIREBASE_AUTH_EMULATOR_HOST": ""}),
            mock.patch.object(auth.google_id_token, "verify_firebase_token", return_value=wrong),
        ):
            with self.assertRaises(ValueError):
                auth.verify_token("t")

    def test_ユーザーIDがないトークンははじく(self):
        for sub in (None, "", "x" * 129):
            with (
                self.subTest(sub=sub),
                mock.patch.dict("os.environ", {"FIREBASE_AUTH_EMULATOR_HOST": ""}),
                mock.patch.object(auth.google_id_token, "verify_firebase_token", return_value=self.claims(sub=sub)),
            ):
                with self.assertRaises(ValueError):
                    auth.verify_token("t")
