"""用途タグ(#134)の HTTP → 本物の PostgreSQL のテスト。Firebase の確認だけ mock にする。

TEST_DATABASE_URL(消してよいテスト用 DB)がないときはスキップする。
"""

import os
import threading
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient

from core import auth
from tests.test_stock_create import bulk_payload, count_payload
from tests.test_stocks import make_app, stocks


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StockTagDatabaseHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine
        from sqlalchemy.engine import make_url

        url = make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg")
        cls.engine = create_engine(url)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(config, "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from routers import stock_tags
        from services.account_repository import SqlAccountRepository

        self.uids = {token: "tag-test-" + uuid4().hex for token in ("a", "b", "new")}
        with Session(self.engine) as db:
            repo = SqlAccountRepository(db)
            self.a, _ = repo.create_if_absent(self.uids["a"], None)
            self.b, _ = repo.create_if_absent(self.uids["b"], None)

        def get_test_db():
            with Session(self.engine) as db:
                yield db

        app = make_app()
        app.include_router(stock_tags.router)
        app.dependency_overrides[stocks.get_db] = get_test_db
        self.client = TestClient(app, raise_server_exceptions=False)
        patcher = mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": self.uids[token]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session

        from models import Household

        with Session(self.engine) as db:
            db.execute(delete(Household).where(Household.id.in_([self.a.household_id, self.b.household_id])))
            db.commit()
        self.client.close()

    def request(self, method, path="/v1/stocks", token="a", **kwargs):
        return self.client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)

    def post(self, token="a", **changes):
        response = self.request("POST", token=token, json=count_payload(**changes))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def tag_list(self, token="a"):
        response = self.request("GET", "/v1/stock-tags", token=token)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def end_trial(self, household_id):
        """お試しが終わった無料の家庭にする(有料の機能は使えない)。"""
        from sqlalchemy import update
        from sqlalchemy.orm import Session

        from models import Household

        with Session(self.engine) as db:
            db.execute(update(Household).where(Household.id == household_id).values(
                plan_code="free", trial_started_at=datetime.now(UTC) - timedelta(days=365),
            ))
            db.commit()

    def add_tags(self, household_id, count):
        from sqlalchemy import insert
        from sqlalchemy.orm import Session

        from models import StockTag

        with Session(self.engine) as db:
            db.execute(insert(StockTag), [
                {"household_id": household_id, "name": f"タグ{i}"} for i in range(count)
            ])
            db.commit()

    def assert_validation_field(self, response, field):
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.assertIn(field, [d["field"] for d in response.json()["error"]["details"]])

    def test_post_normalizes_tags_and_they_appear_in_every_response(self):
        created = self.post(tags=["#キャンプ", " ＃体調不良 ", "キャンプ", "# 子どもの風邪用"])
        self.assertEqual(created["tags"], ["キャンプ", "体調不良", "子どもの風邪用"])
        detail = self.request("GET", f"/v1/stocks/{created['id']}").json()
        self.assertEqual(detail["tags"], created["tags"])
        self.assertEqual(self.request("GET").json()["items"][0]["tags"], created["tags"])
        self.assertEqual([(t["name"], t["stock_count"]) for t in self.tag_list()],
                         [("キャンプ", 1), ("体調不良", 1), ("子どもの風邪用", 1)])

    def test_tags_are_optional_and_always_returned_as_list(self):
        created = self.post()
        self.assertEqual(created["tags"], [])
        bulk = self.request("POST", json=bulk_payload(tags=[]))
        self.assertEqual(bulk.status_code, 201, bulk.text)
        self.assertEqual(bulk.json()["tags"], [])
        self.assertEqual([item["tags"] for item in self.request("GET").json()["items"]], [[], []])
        self.assertEqual(self.tag_list(), [])

    def test_invalid_tags_are_rejected_with_field_path_and_nothing_is_saved(self):
        for tags, field in ((["", "a"], "tags[0]"), (["a", "#"], "tags[1]"), (["＃ "], "tags[0]"),
                            (["##二重"], "tags[0]"), (["あ" * 21], "tags[0]"), (["改\n行"], "tags[0]"),
                            ([1], "tags[0]"), (None, "tags"), ("キャンプ", "tags"),
                            (["1", "2", "3", "4", "5", "6"], "tags")):
            with self.subTest(tags=tags):
                self.assert_validation_field(self.request("POST", json=count_payload(tags=tags)), field)
        self.assertEqual(self.request("GET").json()["items"], [])
        self.assertEqual(self.tag_list(), [])

    def test_limit_per_stock_counts_after_removing_duplicates_and_hash(self):
        created = self.post(tags=["a", "#a", "b", "c", "d", "e", " e "])
        self.assertEqual(created["tags"], ["a", "b", "c", "d", "e"])
        self.assertEqual(self.post(tags=["#" + "あ" * 20])["tags"], ["あ" * 20])

    def test_patch_replaces_whole_list_keeps_on_omit_and_increments_version(self):
        created = self.post(tags=["キャンプ", "体調不良"])
        omitted = self.request("PATCH", f"/v1/stocks/{created['id']}", json={"expected_version": 1, "quantity": 2})
        self.assertEqual(omitted.status_code, 200, omitted.text)
        self.assertEqual(omitted.json()["tags"], ["キャンプ", "体調不良"])

        replaced = self.request("PATCH", f"/v1/stocks/{created['id']}",
                                json={"expected_version": 2, "tags": ["#体調不良", "夜食"]})
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual(replaced.json()["tags"], ["体調不良", "夜食"])
        self.assertEqual(replaced.json()["version"], 3)
        self.assertEqual(replaced.json()["quantity"], 2)

        cleared = self.request("PATCH", f"/v1/stocks/{created['id']}", json={"expected_version": 3, "tags": []})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual(cleared.json()["tags"], [])
        self.assertEqual(cleared.json()["version"], 4)
        # 外したタグも候補として残る
        self.assertEqual([(t["name"], t["stock_count"]) for t in self.tag_list()],
                         [("キャンプ", 0), ("体調不良", 0), ("夜食", 0)])

    def test_patch_rejects_null_and_invalid_tags_without_changes(self):
        created = self.post(tags=["キャンプ"])
        for tags, field in ((None, "tags"), ([""], "tags[0]"), (["1", "2", "3", "4", "5", "6"], "tags")):
            with self.subTest(tags=tags):
                response = self.request("PATCH", f"/v1/stocks/{created['id']}",
                                        json={"expected_version": 1, "tags": tags})
                self.assert_validation_field(response, field)
        detail = self.request("GET", f"/v1/stocks/{created['id']}").json()
        self.assertEqual((detail["version"], detail["tags"]), (1, ["キャンプ"]))

    def test_existing_tag_is_reused_and_counted_per_stock(self):
        first = self.post(tags=["キャンプ"])
        second = self.post(tags=["#キャンプ", "非常袋"])
        self.assertEqual(second["tags"], ["キャンプ", "非常袋"])
        tags = self.tag_list()
        self.assertEqual([(t["name"], t["stock_count"]) for t in tags], [("キャンプ", 2), ("非常袋", 1)])
        self.assertTrue(all(t["id"].isdigit() for t in tags))
        self.assertEqual(self.request("DELETE", f"/v1/stocks/{first['id']}").status_code, 204)
        self.assertEqual([(t["name"], t["stock_count"]) for t in self.tag_list()], [("キャンプ", 1), ("非常袋", 1)])

    def test_tags_are_separated_by_household(self):
        self.post(tags=["キャンプ"])
        self.post(token="b", tags=["キャンプ", "b だけ"])
        self.assertEqual([t["name"] for t in self.tag_list()], ["キャンプ"])
        b_tags = self.tag_list("b")
        self.assertEqual([(t["name"], t["stock_count"]) for t in b_tags], [("キャンプ", 1), ("b だけ", 1)])
        self.assertNotIn(b_tags[0]["id"], [t["id"] for t in self.tag_list()])

    def test_household_limit_allows_existing_names_but_not_new_ones(self):
        self.add_tags(self.a.household_id, 49)
        self.post(tags=["50こめ"])
        over = self.request("POST", json=count_payload(tags=["タグ0", "51こめ"]))
        self.assert_validation_field(over, "tags")
        self.assertEqual(len(self.request("GET").json()["items"]), 1)
        self.assertEqual(self.post(tags=["タグ0", "50こめ"])["tags"], ["タグ0", "50こめ"])
        created = self.post()
        patched = self.request("PATCH", f"/v1/stocks/{created['id']}", json={"expected_version": 1, "tags": ["51こめ"]})
        self.assert_validation_field(patched, "tags")
        self.assertEqual(len(self.tag_list()), 50)
        # ほかの家庭の上限には数えない
        self.assertEqual(self.post(token="b", tags=["51こめ"])["tags"], ["51こめ"])

    def test_concurrent_new_tags_do_not_exceed_household_limit(self):
        from sqlalchemy.orm import Session

        from core.errors import ApiException
        from services.stock_service import StockService

        self.add_tags(self.a.household_id, 49)
        first_id = int(self.post()["id"])
        second_id = int(self.post()["id"])
        results = {}

        with Session(self.engine) as first:
            StockService(first)._replace_tags(self.a.household_id, first_id, ["はやい方"])

            def second_request():
                with Session(self.engine) as second:
                    try:
                        StockService(second)._replace_tags(self.a.household_id, second_id, ["おそい方"])
                        second.commit()
                        results["second"] = "saved"
                    except ApiException as exc:
                        second.rollback()
                        results["second"] = exc.status_code

            thread = threading.Thread(target=second_request)
            thread.start()
            thread.join(0.5)
            # 1つめが commit するまで、2つめは家庭のロックで待つ
            self.assertTrue(thread.is_alive())
            first.commit()
        thread.join(10)
        self.assertEqual(results, {"second": 422})
        self.assertEqual(len(self.tag_list()), 50)

    def test_free_household_can_view_and_filter_but_cannot_change_tags(self):
        created = self.post(tags=["キャンプ", "体調不良"])
        self.end_trial(self.a.household_id)

        denied = self.request("POST", json=count_payload(tags=["キャンプ"]))
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["error"]["code"], "PAID_FEATURE_REQUIRED")
        self.assertEqual(len(self.request("GET").json()["items"]), 1)
        self.assertEqual(self.post(tags=[])["tags"], [])

        path = f"/v1/stocks/{created['id']}"
        for tags in (["キャンプ"], [], ["キャンプ", "体調不良", "新しい"]):
            with self.subTest(tags=tags):
                response = self.request("PATCH", path, json={"expected_version": 1, "tags": tags})
                self.assertEqual(response.status_code, 403, response.text)
                self.assertEqual(response.json()["error"]["code"], "PAID_FEATURE_REQUIRED")
        detail = self.request("GET", path).json()
        self.assertEqual((detail["version"], detail["tags"]), (1, ["キャンプ", "体調不良"]))

        # 順番だけちがう・# 付き・省略は「変えていない」ので、無料でもほかの項目を直せる
        same = self.request("PATCH", path, json={"expected_version": 1, "tags": ["#体調不良", "キャンプ"]})
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()["tags"], ["キャンプ", "体調不良"])
        other = self.request("PATCH", path, json={"expected_version": 2, "name": "サバ缶"})
        self.assertEqual(other.status_code, 200, other.text)
        self.assertEqual(other.json()["tags"], ["キャンプ", "体調不良"])

        self.assertEqual([(t["name"], t["stock_count"]) for t in self.tag_list()], [("キャンプ", 1), ("体調不良", 1)])
        # お試しが終わっても、付いているタグは一覧で見える(画面でしぼりこめる。12/5 決定)
        listed = {item["id"]: item["tags"] for item in self.request("GET").json()["items"]}
        self.assertEqual(listed[created["id"]], ["キャンプ", "体調不良"])

    def test_failed_patch_does_not_leave_new_tags(self):
        created = self.post(tags=["キャンプ"])
        conflict = self.request("PATCH", f"/v1/stocks/{created['id']}",
                                json={"expected_version": 9, "tags": ["新しいタグ"]})
        self.assertEqual(conflict.status_code, 409, conflict.text)
        bad_master = self.request("PATCH", f"/v1/stocks/{created['id']}",
                                  json={"expected_version": 1, "tags": ["新しいタグ"], "unit_code": "nope"})
        self.assertEqual(bad_master.status_code, 422, bad_master.text)
        self.assertEqual([t["name"] for t in self.tag_list()], ["キャンプ"])

    def test_stock_tags_requires_authentication_and_initialized_account(self):
        self.assertEqual(self.client.get("/v1/stock-tags").status_code, 401)
        response = self.request("GET", "/v1/stock-tags", token="new")
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
