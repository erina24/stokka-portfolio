"""GET・PUT /v1/family を、本物の DB(PostgreSQL)で確かめる(#32)。Firebase の確認だけ差しかえる。

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く(開発用の DB は使わない)。
"""

import os
import unittest
from unittest import mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import auth
from core.errors import register_error_handlers

# import のときに DB の URL の形だけいるので、仮の URL を入れておく
with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused"}):
    from routers import family, me

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def make_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(family.router)
    app.include_router(me.router)
    return app


def adult(**overrides) -> dict:
    return {"member_id": None, "nickname": "おとな1", "age_group": "adult", "dislikes": []} | overrides


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class FamilyApiDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine
        from sqlalchemy.engine import make_url
        from sqlalchemy.orm import Session

        from seed import load_food_tags, upsert_food_tags

        url = make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg")
        cls.engine = create_engine(url)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(config, "head")
        # 苦手な物の候補(food_tags)を入れておく
        with Session(cls.engine) as db, db.begin():
            upsert_food_tags(db, load_food_tags())

    @classmethod
    def tearDownClass(cls):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import FoodTag

        with Session(cls.engine) as db, db.begin():
            db.execute(delete(FoodTag))
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from services.account_repository import SqlAccountRepository

        self.uids = {token: "family-test-" + uuid4().hex for token in ("a", "b", "new")}
        with Session(self.engine) as db:
            repo = SqlAccountRepository(db)
            self.a, _ = repo.create_if_absent(self.uids["a"], None)
            self.b, _ = repo.create_if_absent(self.uids["b"], None)

        def get_test_db():
            with Session(self.engine) as db:
                yield db

        app = make_app()
        app.dependency_overrides[family.get_db] = get_test_db
        app.dependency_overrides[me.get_db] = get_test_db
        self.client = TestClient(app, raise_server_exceptions=False)
        patcher = mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": self.uids[token]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import Household

        # 家庭を消すと、家族・苦手な物も消える(CASCADE)
        with Session(self.engine) as db, db.begin():
            db.execute(delete(Household).where(Household.id.in_([self.a.household_id, self.b.household_id])))
        self.client.close()

    def request(self, method, token="a", **kwargs):
        return self.client.request(method, "/v1/family", headers={"Authorization": f"Bearer {token}"}, **kwargs)

    def setup_complete(self, token="a") -> bool:
        from sqlalchemy.orm import Session

        from services.account_repository import SqlAccountRepository

        with Session(self.engine) as db:
            return SqlAccountRepository(db).find_by_uid(self.uids[token]).family_setup_complete

    def test_get_before_setup_returns_empty_family(self):
        response = self.request("GET")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"cooking_time_minutes": None, "members": [], "family_setup_complete": False})
        self.assertFalse(self.setup_complete())

    def test_put_saves_family_and_get_returns_the_same(self):
        payload = {
            "cooking_time_minutes": 20,
            "members": [
                adult(),
                {
                    "member_id": None,
                    "nickname": "こども1",
                    "age_group": "preschool",
                    "dislikes": [
                        # 候補から選んだ物は、名前・グループを food_tags の物にする(送った名前は使わない)
                        {"kind": "ingredient", "name": "さかな", "tag_code": "fish", "group_code": None},
                        {"kind": "flavor", "name": "からめ", "tag_code": "spicy", "group_code": None},
                        # 自由入力(グループの「+ ここに追加」から)
                        {"kind": "ingredient", "name": "しいたけ", "tag_code": None, "group_code": "vegetables_mushrooms"},
                    ],
                },
            ],
        }
        response = self.request("PUT", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["cooking_time_minutes"], 20)
        self.assertTrue(body["family_setup_complete"])
        self.assertEqual([m["nickname"] for m in body["members"]], ["おとな1", "こども1"])
        self.assertTrue(all(m["member_id"].isdigit() for m in body["members"]))
        self.assertEqual(
            body["members"][1]["dislikes"],
            [
                {"kind": "ingredient", "name": "魚", "tag_code": "fish", "group_code": "fish_meat"},
                {"kind": "flavor", "name": "からめ", "tag_code": "spicy", "group_code": None},
                {"kind": "ingredient", "name": "しいたけ", "tag_code": None, "group_code": "vegetables_mushrooms"},
            ],
        )
        self.assertEqual(self.request("GET").json(), body)
        # GET /v1/me の family_setup_complete も変わる
        self.assertTrue(self.setup_complete())

    def test_put_updates_adds_and_removes_members(self):
        first = self.request(
            "PUT",
            json={
                "cooking_time_minutes": 10,
                "members": [
                    adult(dislikes=[{"kind": "ingredient", "name": "トマト", "tag_code": "tomato"}]),
                    adult(nickname="おとな2"),
                ],
            },
        ).json()
        keep_id, removed_id = first["members"][0]["member_id"], first["members"][1]["member_id"]

        # 1人目は更新(同じ苦手な物をもう一度送っても UNIQUE にぶつからない)・2人目は送らない・新しい人を足す
        response = self.request(
            "PUT",
            json={
                "cooking_time_minutes": 30,
                "members": [
                    {"member_id": None, "nickname": "あかちゃん", "age_group": "infant", "dislikes": []},
                    adult(
                        member_id=keep_id,
                        nickname="おとなA",
                        dislikes=[
                            {"kind": "ingredient", "name": "トマト", "tag_code": "tomato"},
                            {"kind": "ingredient", "name": "ピーマン", "tag_code": "green_pepper"},
                        ],
                    ),
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["cooking_time_minutes"], 30)
        ids = [m["member_id"] for m in body["members"]]
        # 送った順に並ぶ。更新した人の ID は変わらない。送らなかった人はいない
        self.assertEqual(ids[1], keep_id)
        self.assertNotIn(removed_id, ids)
        self.assertEqual(body["members"][1]["nickname"], "おとなA")
        self.assertEqual([d["tag_code"] for d in body["members"][1]["dislikes"]], ["tomato", "green_pepper"])
        self.assertEqual(self.request("GET").json(), body)

    def test_member_id_of_another_household_is_404_and_nothing_changes(self):
        other = self.request("PUT", token="b", json={"cooking_time_minutes": 20, "members": [adult()]}).json()
        other_id = other["members"][0]["member_id"]

        response = self.request("PUT", json={"cooking_time_minutes": 20, "members": [adult(member_id=other_id)]})
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        # 自分の家族は空のまま・ほかの家庭の家族も変わらない
        self.assertEqual(self.request("GET").json()["members"], [])
        self.assertEqual(self.request("GET", token="b").json(), other)

    def test_unknown_tag_code_is_422_with_field_and_nothing_changes(self):
        saved = self.request("PUT", json={"cooking_time_minutes": 20, "members": [adult()]}).json()
        response = self.request(
            "PUT",
            json={
                "cooking_time_minutes": 30,
                "members": [
                    adult(
                        member_id=saved["members"][0]["member_id"],
                        dislikes=[
                            {"kind": "ingredient", "name": "なにか", "tag_code": "no_such_tag"},
                            # 味付けの候補を食材として送った
                            {"kind": "ingredient", "name": "からめ", "tag_code": "spicy"},
                        ],
                    )
                ],
            },
        )
        self.assertEqual(response.status_code, 422, response.text)
        error = response.json()["error"]
        self.assertEqual(error["code"], "VALIDATION_ERROR")
        self.assertEqual(
            [d["field"] for d in error["details"]],
            ["members[0].dislikes[0].tag_code", "members[0].dislikes[1].tag_code"],
        )
        self.assertEqual(self.request("GET").json(), saved)

    def test_get_me_turns_true_after_family_is_saved(self):
        # 画面は GET /v1/me の family_setup_complete で、家族の条件の画面に行くかを決める
        headers = {"Authorization": "Bearer a"}
        self.assertIs(self.client.get("/v1/me", headers=headers).json()["family_setup_complete"], False)
        self.request("PUT", json={"cooking_time_minutes": 20, "members": [adult()]})
        self.assertIs(self.client.get("/v1/me", headers=headers).json()["family_setup_complete"], True)

    def test_puts_at_the_same_time_do_not_mix_families(self):
        # 同じ家庭の PUT が同時に来ても、どちらか一方の家族だけが残る(家庭の行のロック)。
        # ロックがないと、どちらも「今の家族は0人」と読んで、2人+3人=5人になってしまう
        from concurrent.futures import ThreadPoolExecutor

        two = {"cooking_time_minutes": 10, "members": [adult(nickname=f"A{i}") for i in range(2)]}
        three = {"cooking_time_minutes": 30, "members": [adult(nickname=f"B{i}") for i in range(3)]}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda body: self.request("PUT", json=body), [two, three]))
        self.assertEqual([r.status_code for r in results], [200, 200])

        body = self.request("GET").json()
        names = [m["nickname"] for m in body["members"]]
        self.assertIn(names, (["A0", "A1"], ["B0", "B1", "B2"]))
        self.assertEqual(body["cooking_time_minutes"], 10 if len(names) == 2 else 30)

    def test_account_not_initialized_is_404(self):
        response = self.request("GET", token="new")
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")


if __name__ == "__main__":
    unittest.main()
