"""GET /v1/food-tags(苦手な物の候補)を本物の DB(PostgreSQL)で確かめる(#32)。Firebase の確認だけ差しかえる。

TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く(開発用の DB は使わない)。
"""

import os
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import auth
from core.errors import register_error_handlers

# import のときに DB の URL の形だけいるので、仮の URL を入れておく
with mock.patch.dict(os.environ, {"DATABASE_URL": os.getenv("DATABASE_URL") or "postgresql://unused@localhost/unused"}):
    from routers import food_tags

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class FoodTagsApiDatabaseTests(unittest.TestCase):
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
        cls.rows = load_food_tags()
        with Session(cls.engine) as db, db.begin():
            upsert_food_tags(db, cls.rows)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        def get_test_db():
            with Session(self.engine) as db:
                yield db

        app = FastAPI()
        register_error_handlers(app)
        app.include_router(food_tags.router)
        app.dependency_overrides[food_tags.get_db] = get_test_db
        self.client = TestClient(app, raise_server_exceptions=False)
        patcher = mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": "food-tags-test"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.client.close()

    def get(self):
        return self.client.get("/v1/food-tags", headers={"Authorization": "Bearer t"})

    def test_needs_login(self):
        self.assertEqual(self.client.get("/v1/food-tags").status_code, 401)

    def test_returns_every_ingredient_and_flavor_once(self):
        response = self.get()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        returned = [tag["code"] for group in body["ingredient_groups"] for tag in group["tags"]]
        returned += [tag["code"] for tag in body["ungrouped_ingredients"]]
        returned += [tag["code"] for tag in body["flavors"]]
        # seed の食材・味付けがすべて、1回ずつ出る(other は出ない)
        expected = {row["code"] for row in self.rows if row["kind"] in ("ingredient", "flavor")}
        self.assertEqual(len(returned), len(set(returned)))
        self.assertEqual(set(returned), expected)

    def test_tags_are_in_their_groups(self):
        body = self.get().json()
        group_of = {row["code"]: row.get("group_code") for row in self.rows}
        for group in body["ingredient_groups"]:
            for tag in group["tags"]:
                self.assertEqual(group_of[tag["code"]], group["group_code"])
        flavor_codes = {row["code"] for row in self.rows if row["kind"] == "flavor"}
        self.assertEqual({tag["code"] for tag in body["flavors"]}, flavor_codes)


if __name__ == "__main__":
    unittest.main()
