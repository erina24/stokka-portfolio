"""HTTP -> real SQLAlchemy/PostgreSQL tests; Firebase verification alone is mocked.

Requires TEST_DATABASE_URL pointing to a disposable test DB, never development
data. Existing migration tests in the full suite recreate that database.
"""

import os
import unittest
from datetime import date
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient

from core import auth
from tests.test_stock_create import bulk_payload, count_payload
from tests.test_stocks import make_app, stocks


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StockDatabaseHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config
        from pathlib import Path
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
        from services.account_repository import SqlAccountRepository

        self.uids = {token: "stock-test-" + uuid4().hex for token in ("a", "b", "new")}
        with Session(self.engine) as db:
            repo = SqlAccountRepository(db)
            self.a, _ = repo.create_if_absent(self.uids["a"], None)
            self.b, _ = repo.create_if_absent(self.uids["b"], None)

        def get_test_db():
            with Session(self.engine) as db:
                yield db

        app = make_app()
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

    def add_source_template(self):
        from sqlalchemy import delete, select
        from sqlalchemy.orm import Session
        from models import Category, ItemTemplate

        with Session(self.engine) as db:
            category = db.scalar(select(Category).where(Category.code == "fish"))
            template = ItemTemplate(name="登録経路の専用ひな形", category_id=category.id)
            db.add(template)
            db.flush()
            template_id = template.id
            db.commit()

        def cleanup():
            with Session(self.engine) as db:
                db.execute(delete(ItemTemplate).where(ItemTemplate.id == template_id))
                db.commit()

        self.addCleanup(cleanup)
        return template_id

    def test_registration_sources_save_and_reappear_in_all_stock_responses(self):
        from sqlalchemy.orm import Session
        from models import StockItem

        template_id = self.add_source_template()
        cases = ({}, {"input_method": "manual", "template_id": None},
                 {"input_method": "photo"}, {"input_method": "photo", "template_id": None},
                 {"input_method": "template", "template_id": str(template_id)},
                 {"input_method": "template", "template_id": "0" * 5000 + str(template_id)})
        for changes in cases:
            with self.subTest(changes={k: str(v)[:30] for k, v in changes.items()}):
                response = self.request("POST", json=count_payload(**changes))
                self.assertEqual(response.status_code, 201, response.text)
                item = response.json()
                method = changes.get("input_method", "manual")
                expected_id = str(template_id) if method == "template" else None
                self.assertEqual((item["input_method"], item["template_id"]), (method, expected_id))
                with Session(self.engine) as db:
                    row = db.get(StockItem, int(item["id"]))
                    self.assertEqual(row.input_method, method)
                    self.assertEqual(row.item_template_id, template_id if method == "template" else None)
                self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)
                self.assertIn(item, self.request("GET").json()["items"])
                updated = self.request("PATCH", "/v1/stocks/" + item["id"],
                                       json={"expected_version": 1, "quantity": 4})
                self.assertEqual(updated.status_code, 200, updated.text)
                self.assertEqual(updated.json(), {**item, "version": 2, "quantity": 4})
                self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), updated.json())

    def test_deleted_template_keeps_source_but_returns_null_reference(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session
        from models import ItemTemplate

        tid = self.add_source_template()
        response = self.request("POST", json=count_payload(input_method="template", template_id=str(tid)))
        self.assertEqual(response.status_code, 201, response.text)
        item = response.json()
        with Session(self.engine) as db:
            db.execute(delete(ItemTemplate).where(ItemTemplate.id == tid))
            db.commit()
        expected = {**item, "template_id": None}
        self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), expected)
        self.assertEqual(self.request("GET").json(), {"items": [expected]})
        patched = self.request("PATCH", "/v1/stocks/" + item["id"],
                               json={"expected_version": 1, "name": "編集後"})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json(), {**expected, "version": 2, "name": "編集後"})
        rejected = self.request("POST", json=count_payload(input_method="template", template_id=str(tid)))
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(rejected.json()["error"]["details"][0]["field"], "template_id")

    def test_missing_template_and_invalid_source_never_save_stock(self):
        from sqlalchemy import func, select
        from sqlalchemy.orm import Session
        from models import StockItem

        for changes, field in (({"input_method": "template", "template_id": "9223372036854775807"}, "template_id"),
                               ({"input_method": "template", "template_id": "9223372036854775808"}, "template_id"),
                               ({"input_method": "template", "template_id": "abc"}, "template_id"),
                               ({"input_method": "template"}, "template_id"),
                               ({"template_id": "1"}, "template_id"),
                               ({"input_method": "photo", "template_id": "1"}, "template_id"),
                               ({"input_method": None}, "input_method")):
            with self.subTest(changes=changes):
                response = self.request("POST", json=count_payload(**changes))
                self.assertEqual(response.status_code, 422, response.text)
                error = response.json()["error"]
                self.assertEqual(error["code"], "VALIDATION_ERROR")
                self.assertEqual(error["details"][0]["field"], field)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(StockItem).where(
                StockItem.household_id == self.a.household_id,
            )), 0)

    def test_template_selection_does_not_overwrite_user_edits_or_null_expiry(self):
        tid = self.add_source_template()
        payload = bulk_payload(input_method="template", template_id=str(tid), name="利用者の編集した商品名",
                               quantity_type="bulk", remaining_level="empty", expires_on=None,
                               expiry_precision=None, expiry_type=None, category_major_code="other",
                               category_major_custom="利用者の分類", category_minor_code=None,
                               content_amount=0.01, content_unit="g")
        response = self.request("POST", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        item = response.json()
        for field, value in payload.items():
            self.assertEqual(item[field], value)
        self.assertIsNone(item["quantity"])
        self.assertIsNone(item["unit_code"])
        self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)

    def test_registration_fields_cannot_be_changed_by_patch_and_conflict_is_preserved(self):
        tid = self.add_source_template()
        response = self.request("POST", json=count_payload(input_method="template", template_id=str(tid)))
        self.assertEqual(response.status_code, 201, response.text)
        item = response.json()
        path = "/v1/stocks/" + item["id"]
        for changes in ({"input_method": "template"}, {"input_method": "photo"}, {"input_method": None},
                        {"template_id": str(tid)}, {"template_id": None}):
            with self.subTest(changes=changes):
                response = self.request("PATCH", path, json={"expected_version": 1, **changes})
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(self.request("GET", path).json(), item)
        updated = self.request("PATCH", path, json={"expected_version": 1, "expiry_type": "estimated"})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json(), {**item, "version": 2, "expiry_type": "estimated"})
        conflict = self.request("PATCH", path, json={"expected_version": 1, "quantity": 1})
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.json()["error"]["code"], "STOCK_CONFLICT")
        self.assertEqual(self.request("GET", path).json(), updated.json())

    def test_registration_sources_remain_household_scoped_with_shared_template(self):
        tid = self.add_source_template()
        items = {}
        for token in ("a", "b"):
            response = self.request("POST", token=token,
                                    json=count_payload(input_method="template", template_id=str(tid)))
            self.assertEqual(response.status_code, 201, response.text)
            items[token] = response.json()
        for token, other in (("a", "b"), ("b", "a")):
            self.assertEqual(self.request("GET", token=token).json(), {"items": [items[token]]})
            path = "/v1/stocks/" + items[other]["id"]
            for method, kwargs in (("GET", {}), ("PATCH", {"json": {"expected_version": 1, "quantity": 2}})):
                response = self.request(method, path, token=token, **kwargs)
                self.assertEqual(response.status_code, 404, response.text)
                self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        uninitialized = self.request("POST", token="new",
                                     json=count_payload(input_method="template", template_id=str(tid)))
        self.assertEqual(uninitialized.status_code, 404, uninitialized.text)
        self.assertEqual(uninitialized.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")

    def test_patch_does_not_restore_template_deleted_after_snapshot(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session
        from models import ItemTemplate
        from services.stock_service import StockService

        tid = self.add_source_template()
        response = self.request("POST", json=count_payload(input_method="template", template_id=str(tid)))
        self.assertEqual(response.status_code, 201, response.text)
        item = response.json()
        original = StockService.get_stock
        deleted = False

        def read_then_delete(service, household_id, stock_id):
            nonlocal deleted
            snapshot = original(service, household_id, stock_id)
            if not deleted:
                deleted = True
                with Session(self.engine) as updater:
                    updater.execute(delete(ItemTemplate).where(ItemTemplate.id == tid))
                    updater.commit()
            return snapshot

        with mock.patch.object(StockService, "get_stock", autospec=True, side_effect=read_then_delete):
            response = self.request("PATCH", "/v1/stocks/" + item["id"],
                                    json={"expected_version": 1, "quantity": 5})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {**item, "template_id": None, "quantity": 5, "version": 2})

    def test_template_reference_is_locked_before_insert_until_commit(self):
        from sqlalchemy import delete, text
        from sqlalchemy.exc import OperationalError
        from sqlalchemy.orm import Session
        from models import ItemTemplate
        from services.stock_service import StockService

        tid = self.add_source_template()
        original = StockService._master
        checked = False

        def try_deleting_template(service, *args):
            nonlocal checked
            if not checked:
                checked = True
                with Session(self.engine) as other:
                    other.execute(text("SET LOCAL lock_timeout = '100ms'"))
                    with self.assertRaises(OperationalError) as caught:
                        other.execute(delete(ItemTemplate).where(ItemTemplate.id == tid))
                    self.assertEqual(caught.exception.orig.sqlstate, "55P03")
                    other.rollback()
            return original(service, *args)

        with mock.patch.object(StockService, "_master", autospec=True, side_effect=try_deleting_template):
            response = self.request("POST", json=count_payload(input_method="template", template_id=str(tid)))
        self.assertTrue(checked)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["template_id"], str(tid))

    def test_post_persists_across_requests_and_returns_identical_detail(self):
        payload = count_payload(content_amount=70.12, content_unit="g", storage_location_code="pantry")
        response = self.request("POST", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertIsInstance(body["id"], str)
        self.assertEqual(body["version"], 1)
        for key, value in payload.items():
            self.assertEqual(body[key], value)
        self.assertEqual(self.request("GET").json(), {"items": [body]})
        self.assertEqual(self.request("GET", "/v1/stocks/" + body["id"]).json(), body)

    def test_use_by_is_preserved_by_post_list_and_detail(self):
        response = self.request("POST", json=count_payload(expiry_type="use_by"))
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        self.assertEqual(created["expiry_type"], "use_by")

        listing = self.request("GET")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["items"], [created])
        self.assertEqual(listing.json()["items"][0]["expiry_type"], "use_by")

        detail = self.request("GET", "/v1/stocks/" + created["id"])
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json(), created)
        self.assertEqual(detail.json()["expiry_type"], "use_by")

    def test_bulk_and_explicit_nulls_survive_database_defaults(self):
        response = self.request("POST", json=bulk_payload(category_minor_code=None))
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        for key in ("quantity", "unit_code", "expiry_type", "category_minor_code", "storage_location_code",
                    "content_amount", "content_unit"):
            self.assertIn(key, body)
            self.assertIsNone(body[key], key)
        self.assertEqual(self.request("GET").json()["items"][0], body)

    def test_null_expiry_post_list_detail_and_raw_database_round_trip(self):
        from sqlalchemy.orm import Session
        from models import StockItem

        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        created = []
        for payload in (count_payload(quantity=0, **nulls), bulk_payload(remaining_level="empty", **nulls)):
            response = self.request("POST", json=payload)
            self.assertEqual(response.status_code, 201, response.text)
            body = response.json()
            created.append(body)
            with Session(self.engine) as db:
                saved = db.get(StockItem, int(body["id"]))
                self.assertEqual(saved.household_id, self.a.household_id)
                for field in nulls:
                    self.assertIn(field, body)
                    self.assertIsNone(body[field])
                    self.assertIsNone(getattr(saved, field), field)
            detail = self.request("GET", "/v1/stocks/" + body["id"])
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json(), body)
        listing = self.request("GET")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json(), {"items": created})

    def test_null_expiry_sorts_last_with_stable_id_ties(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        undated = self.create_item(quantity=0, **nulls)
        late = self.create_item(expires_on="2028-01-31")
        early = self.create_item(quantity=0, expires_on="2020-01-31")
        same_date = self.create_item(expires_on="2028-01-31")
        response = self.request("POST", json=bulk_payload(remaining_level="empty", **nulls))
        self.assertEqual(response.status_code, 201, response.text)
        empty_bulk = response.json()
        self.assertEqual(self.request("GET").json(), {"items": [early, late, same_date, undated, empty_bulk]})

    def test_null_expiry_clear_and_repurchase_preserve_existing_stock_tags(self):
        from sqlalchemy.orm import Session
        from models import StockItemTag, StockTag

        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        for payload, empty, replenish in (
            (count_payload(), {"quantity": 0}, {"quantity": 1}),
            (bulk_payload(), {"remaining_level": "empty"}, {"remaining_level": "half"}),
        ):
            with self.subTest(quantity_type=payload["quantity_type"]):
                response = self.request("POST", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                original = response.json()
                with Session(self.engine) as db:
                    tag = StockTag(household_id=self.a.household_id, name="期限更新テスト" + payload["quantity_type"])
                    db.add(tag)
                    db.flush()
                    tag_id = tag.id
                    db.add(StockItemTag(stock_item_id=int(original["id"]), tag_id=tag_id))
                    db.commit()

                response = self.patch_item(original, **empty, **nulls)
                self.assertEqual(response.status_code, 200, response.text)
                cleared = response.json()
                self.assertEqual(cleared["version"], 2)
                for field in nulls:
                    self.assertIsNone(cleared[field])
                rejected = self.patch_item(cleared, **replenish)
                self.assertEqual(rejected.status_code, 422, rejected.text)
                self.assertEqual(self.request("GET", "/v1/stocks/" + cleared["id"]).json(), cleared)
                response = self.patch_item(cleared, **replenish, expires_on="2028-12-31", expiry_precision="day")
                self.assertEqual(response.status_code, 200, response.text)
                restored = response.json()
                self.assertEqual(restored["version"], 3)
                self.assertIsNone(restored["expiry_type"])
                self.assertEqual(self.request("GET", "/v1/stocks/" + restored["id"]).json(), restored)
                with Session(self.engine) as db:
                    self.assertIsNotNone(db.get(StockItemTag, (int(original["id"]), tag_id)))
                    self.assertEqual(db.get(StockTag, tag_id).household_id, self.a.household_id)

    def test_patch_zero_keeps_dates_then_explicit_clear_and_replenish(self):
        from sqlalchemy.orm import Session
        from models import StockItem

        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        for payload, empty, replenish in (
            (count_payload(expiry_type="estimated"), {"quantity": 0}, {"quantity": 1}),
            (bulk_payload(expiry_type="use_by"), {"remaining_level": "empty"}, {"remaining_level": "low"}),
        ):
            with self.subTest(quantity_type=payload["quantity_type"]):
                response = self.request("POST", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                before = response.json()
                response = self.patch_item(before, **empty)
                self.assertEqual(response.status_code, 200, response.text)
                kept = response.json()
                self.assertEqual(kept, {**before, **empty, "version": 2})
                response = self.patch_item(kept, **nulls)
                self.assertEqual(response.status_code, 200, response.text)
                cleared = response.json()
                self.assertEqual(cleared, {**kept, **nulls, "version": 3})
                response = self.patch_item(cleared, name="期限なしの備蓄")
                self.assertEqual(response.status_code, 200, response.text)
                renamed = response.json()
                self.assertEqual(renamed, {**cleared, "name": "期限なしの備蓄", "version": 4})
                for changes in (replenish, {**replenish, "expires_on": "2027-07-15"},
                                {**replenish, "expiry_precision": "day"},
                                {**replenish, "expires_on": "2024-02-28", "expiry_precision": "month"}):
                    rejected = self.patch_item(renamed, **changes)
                    self.assertEqual(rejected.status_code, 422, rejected.text)
                    self.assertEqual(rejected.json()["error"]["code"], "VALIDATION_ERROR")
                    self.assertEqual(self.request("GET", "/v1/stocks/" + renamed["id"]).json(), renamed)
                # Date kind may remain unknown; do not default it to best_before.
                response = self.patch_item(renamed, **replenish, expires_on="2024-02-29", expiry_precision="month")
                self.assertEqual(response.status_code, 200, response.text)
                replenished = response.json()
                self.assertEqual(replenished, {**renamed, **replenish, "expires_on": "2024-02-29",
                                              "expiry_precision": "month", "version": 5})
                with Session(self.engine) as db:
                    saved = db.get(StockItem, int(renamed["id"]))
                    self.assertEqual(saved.expires_on, date(2024, 2, 29))
                    self.assertEqual(saved.expiry_precision, "month")
                    self.assertIsNone(saved.expiry_type)
                    self.assertEqual(saved.version, 5)

    def test_single_patch_empties_stock_and_clears_expiry_with_one_version_increment(self):
        from sqlalchemy.orm import Session
        from models import StockItem

        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        for payload, empty in (
            (count_payload(expiry_type="estimated"), {"quantity": 0}),
            (bulk_payload(expiry_type="use_by"), {"remaining_level": "empty"}),
        ):
            with self.subTest(quantity_type=payload["quantity_type"]):
                response = self.request("POST", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                before = response.json()
                response = self.patch_item(before, **empty, **nulls)
                self.assertEqual(response.status_code, 200, response.text)
                expected = {**before, **empty, **nulls, "version": before["version"] + 1}
                self.assertEqual(response.json(), expected)

                # Reload through an independent Session, not the PATCH identity map.
                with Session(self.engine) as db:
                    saved = db.get(StockItem, int(before["id"]))
                    self.assertIsNotNone(saved)
                    self.assertEqual(saved.version, before["version"] + 1)
                    self.assertEqual(saved.quantity, expected["quantity"])
                    self.assertEqual(saved.remaining_level, expected["remaining_level"])
                    for field in nulls:
                        self.assertIsNone(getattr(saved, field), field)
                detail = self.request("GET", "/v1/stocks/" + before["id"])
                self.assertEqual(detail.status_code, 200, detail.text)
                self.assertEqual(detail.json(), expected)
                listing = self.request("GET")
                self.assertEqual(listing.status_code, 200, listing.text)
                self.assertIn(expected, listing.json()["items"])

    def test_v04_added_category_codes_survive_post_get_and_patch(self):
        from sqlalchemy import select
        from sqlalchemy.orm import Session
        from models import Category, StockItem, Subcategory

        for major, minor in (
            ("vegetable", "frozen_vegetables"),
            ("chilled", "eggs"),
            ("chilled", "tofu_and_natto"),
            ("chilled", "dairy_products"),
        ):
            with self.subTest(major=major, minor=minor):
                item = self.create_item(category_major_code=major, category_minor_code=minor, unit_code="pack")
                self.assertEqual(item["category_major_code"], major)
                self.assertEqual(item["category_minor_code"], minor)
                detail = self.request("GET", "/v1/stocks/" + item["id"])
                self.assertEqual(detail.status_code, 200, detail.text)
                self.assertEqual(detail.json(), item)
                listing = self.request("GET")
                self.assertEqual(listing.status_code, 200, listing.text)
                self.assertIn(item, listing.json()["items"])

                response = self.patch_item(item, name="分類を保持して編集", quantity=2)
                self.assertEqual(response.status_code, 200, response.text)
                expected = {**item, "name": "分類を保持して編集", "quantity": 2, "version": item["version"] + 1}
                self.assertEqual(response.json(), expected)
                detail = self.request("GET", "/v1/stocks/" + item["id"])
                self.assertEqual(detail.status_code, 200, detail.text)
                self.assertEqual(detail.json(), expected)
                listing = self.request("GET")
                self.assertEqual(listing.status_code, 200, listing.text)
                self.assertIn(expected, listing.json()["items"])
                with Session(self.engine) as db:
                    saved = db.get(StockItem, int(item["id"]))
                    self.assertEqual(db.scalar(select(Category.code).where(Category.id == saved.category_id)), major)
                    self.assertEqual(db.scalar(select(Subcategory.code).where(Subcategory.id == saved.subcategory_id)), minor)

    def test_invalid_expiry_does_not_insert_or_update(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        for payload in (count_payload(**nulls), bulk_payload(**nulls),
                        count_payload(quantity=0, expires_on=None),
                        bulk_payload(remaining_level="empty", expires_on=None),
                        count_payload(quantity=0, expires_on=None, expiry_precision=None)):
            response = self.request("POST", json=payload)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(self.request("GET").json(), {"items": []})
        item = self.create_item()
        for changes in (nulls, {"quantity": 0, "expires_on": None},
                        {"quantity": 0, "expiry_precision": None},
                        {"quantity": 0, "expires_on": None, "expiry_precision": None},
                        {"quantity": 0, **nulls, "expiry_type": "estimated"}):
            response = self.patch_item(item, **changes)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
            self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)

    def test_null_expiry_mode_changes_and_optimistic_lock(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        count = self.create_item(quantity=0, **nulls)
        response = self.patch_item(count, quantity_type="bulk", remaining_level="empty")
        self.assertEqual(response.status_code, 200, response.text)
        bulk = response.json()
        self.assertEqual(bulk, {**count, "quantity_type": "bulk", "quantity": None, "unit_code": None,
                               "remaining_level": "empty", "version": 2})
        conflict = self.patch_item(count, expires_on="2027-07-15", expiry_precision="day")
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.json()["error"]["code"], "STOCK_CONFLICT")
        rejected = self.patch_item(bulk, quantity_type="count", quantity=1, unit_code="can")
        self.assertEqual(rejected.status_code, 422, rejected.text)
        response = self.patch_item(bulk, quantity_type="count", quantity=0, unit_code="can")
        self.assertEqual(response.status_code, 200, response.text)
        final = response.json()
        self.assertEqual(final, {**count, "version": 3})
        self.assertEqual(self.request("GET", "/v1/stocks/" + count["id"]).json(), final)

    def test_null_expiry_stock_is_isolated_and_requires_initialized_account(self):
        nulls = {"expires_on": None, "expiry_precision": None, "expiry_type": None}
        item = self.create_item(quantity=0, **nulls)
        self.assertEqual(self.request("GET", token="b").json(), {"items": []})
        for method in ("GET", "PATCH", "DELETE"):
            response = self.request(method, "/v1/stocks/" + item["id"], token="b",
                                    json={"expected_version": 1, "name": "別家庭"})
            self.assertEqual(response.status_code, 404, response.text)
            self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        response = self.request("POST", token="new", json=count_payload(quantity=0, **nulls))
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
        self.assertEqual(self.request("GET").json(), {"items": [item]})

    def test_estimated_count_and_bulk_are_saved_and_reloaded(self):
        from sqlalchemy.orm import Session
        from models import StockItem

        for make_payload in (count_payload, bulk_payload):
            with self.subTest(quantity_type=make_payload()["quantity_type"]):
                payload = make_payload(
                    name="米", category_major_code="staple", category_minor_code="rice",
                    expiry_type="estimated", expiry_precision="day", expires_on="2027-07-15",
                )
                response = self.request("POST", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                created = response.json()
                with Session(self.engine) as db:
                    saved = db.get(StockItem, int(created["id"]))
                    self.assertEqual(saved.household_id, self.a.household_id)
                    self.assertEqual(saved.expiry_type, "estimated")
                    self.assertEqual(saved.expires_on, date(2027, 7, 15))
                detail = self.request("GET", "/v1/stocks/" + created["id"])
                self.assertEqual(detail.status_code, 200, detail.text)
                self.assertEqual(detail.json(), created)
                listing = self.request("GET")
                self.assertEqual(listing.status_code, 200, listing.text)
                self.assertIn(created, listing.json()["items"])

    def test_existing_estimated_stock_is_readable_and_quantity_patch_keeps_type(self):
        from sqlalchemy import select
        from sqlalchemy.orm import Session
        from models import Category, StockItem, Subcategory, Unit

        # Insert independently of POST, so a response regression cannot be hidden
        # by request validation rejecting estimated before it reaches the DB.
        with Session(self.engine) as db:
            item = StockItem(
                household_id=self.a.household_id, name="保存済みの米", quantity_type="count", quantity=1,
                category_id=db.scalar(select(Category.id).where(Category.code == "staple")),
                subcategory_id=db.scalar(select(Subcategory.id).where(Subcategory.code == "rice")),
                unit_id=db.scalar(select(Unit.id).where(Unit.code == "bag")),
                expiry_type="estimated", expiry_precision="month", expires_on=date(2027, 7, 31),
            )
            db.add(item)
            db.commit()
            stock_id = str(item.id)

        response = self.request("GET", "/v1/stocks/" + stock_id)
        self.assertEqual(response.status_code, 200, response.text)
        current = response.json()
        self.assertEqual(current["expiry_type"], "estimated")
        response = self.patch_item(current, quantity=2)
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertEqual(updated, {**current, "quantity": 2, "version": current["version"] + 1})
        self.assertEqual(self.request("GET").json(), {"items": [updated]})
        self.assertEqual(self.request("GET", "/v1/stocks/" + stock_id).json(), updated)
        self.assertEqual(self.request("GET", token="b").json(), {"items": []})
        for method in ("GET", "PATCH"):
            response = self.request(method, "/v1/stocks/" + stock_id, token="b",
                                    json={"expected_version": updated["version"], "expiry_type": "use_by"})
            self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.request("GET", "/v1/stocks/" + stock_id).json(), updated)

    def test_patch_estimated_transitions_preserve_dates_and_version_conflicts(self):
        item = self.create_item(name="米", category_major_code="staple", category_minor_code="rice")
        for value in ("estimated", "use_by", "best_before", "estimated", None):
            with self.subTest(expiry_type=value):
                response = self.patch_item(item, expiry_type=value)
                self.assertEqual(response.status_code, 200, response.text)
                updated = response.json()
                self.assertEqual(updated, {**item, "expiry_type": value, "version": item["version"] + 1})
                stale = self.patch_item(item, expiry_type="estimated")
                self.assertEqual(stale.status_code, 409, stale.text)
                self.assertEqual(stale.json()["error"]["code"], "STOCK_CONFLICT")
                self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), updated)
                self.assertEqual(self.request("GET").json(), {"items": [updated]})
                item = updated

    def test_estimated_invalid_input_does_not_change_saved_stock(self):
        missing_date = count_payload(expiry_type="estimated")
        del missing_date["expires_on"]
        for payload in (missing_date, count_payload(expiry_type="estimated", expires_on=None),
                        count_payload(expiry_type="estimated", expires_on="2027-07-30"),
                        count_payload(expiry_type="unknown")):
            response = self.request("POST", json=payload)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(self.request("GET").json(), {"items": []})
        item = self.create_item(expiry_type="estimated")
        for changes in ({"expires_on": None}, {"expires_on": "2027-07-30"}, {"expiry_type": "unknown"}):
            response = self.patch_item(item, **changes)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
            self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)

    def test_household_isolation_for_post_list_and_detail(self):
        created = self.request("POST", json=count_payload()).json()
        self.assertEqual(self.request("GET", token="b").json(), {"items": []})
        for stock_id in (created["id"], "9223372036854775807", "9" * 100):
            response = self.request("GET", "/v1/stocks/" + stock_id, token="b")
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        second = self.request("POST", token="b", json=count_payload(name="別家庭の商品"))
        self.assertEqual(second.status_code, 201)
        self.assertEqual(len(self.request("GET").json()["items"]), 1)

    def test_list_is_expiry_sorted_and_does_not_merge_same_name(self):
        for expires_on in ("2028-01-31", "2020-01-31", "2027-01-31"):
            response = self.request("POST", json=count_payload(expires_on=expires_on, quantity=0))
            self.assertEqual(response.status_code, 201, response.text)
        items = self.request("GET").json()["items"]
        self.assertEqual([x["expires_on"] for x in items], ["2020-01-31", "2027-01-31", "2028-01-31"])
        self.assertEqual(len({x["id"] for x in items}), 3)
        self.assertTrue(all(x["quantity"] == 0 for x in items))

    def test_existing_empty_bulk_is_listed(self):
        from sqlalchemy import select
        from sqlalchemy.orm import Session
        from models import Category, StockItem

        with Session(self.engine) as db:
            db.add(StockItem(
                household_id=self.a.household_id, name="空の大袋", quantity_type="bulk", remaining_level="empty",
                category_id=db.scalar(select(Category.id).where(Category.code == "staple")),
                expires_on=date(2020, 1, 1),
            ))
            db.commit()
        response = self.request("GET")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["remaining_level"], "empty")

    def test_master_existence_and_minor_parent_are_validated_without_saving(self):
        for field in ("category_major_code", "category_minor_code", "unit_code", "storage_location_code"):
            with self.subTest(field=field):
                response = self.request("POST", json=count_payload(**{field: "not_registered"}))
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
                self.assertEqual(response.json()["error"]["details"][0]["field"], field)
        response = self.request("POST", json=count_payload(category_minor_code="dried_noodles"))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["details"][0]["field"], "category_minor_code")
        self.assertEqual(self.request("GET").json(), {"items": []})
        self.assertEqual(self.request("POST", json=count_payload()).status_code, 201)

    def test_other_category_and_null_minor_are_preserved(self):
        payload = count_payload(category_major_code="other", category_major_custom="非常食セット", category_minor_code=None)
        response = self.request("POST", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        body = self.request("GET").json()["items"][0]
        self.assertEqual(body["category_major_custom"], "非常食セット")
        self.assertIsNone(body["category_minor_code"])

    def test_other_preset_minors_without_custom_save_and_reappear(self):
        from sqlalchemy.orm import Session
        from models import StockItem, Subcategory

        # Regression examples from Issue #127; these are not API master lists.
        for minor in ("dried_foods", "long_life_milk_and_soy_milk", "nutrition_supplements", "furikake", "snacks"):
            for omit in (False, True):
                with self.subTest(minor=minor, omit=omit):
                    payload = count_payload(category_major_code="other", category_minor_code=minor)
                    if omit:
                        payload.pop("category_major_custom")
                    response = self.request("POST", json=payload)
                    self.assertEqual(response.status_code, 201, response.text)
                    item = response.json()
                    self.assertIsNone(item["category_major_custom"])
                    self.assertEqual(item["category_minor_code"], minor)
                    with Session(self.engine) as db:
                        row = db.get(StockItem, int(item["id"]))
                        self.assertIsNone(row.category_major_custom)
                        self.assertEqual(db.get(Subcategory, row.subcategory_id).code, minor)
                    self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)
                    self.assertIn(item, self.request("GET").json()["items"])
                    patched = self.patch_item(item, quantity=4)
                    self.assertEqual(patched.status_code, 200, patched.text)
                    self.assertEqual(patched.json(), {**item, "quantity": 4, "version": 2})

    def test_other_template_source_keeps_preset_or_user_supplied_custom(self):
        from sqlalchemy import delete, select
        from sqlalchemy.orm import Session
        from models import Category, ItemTemplate, Subcategory

        with Session(self.engine) as db:
            category_id = db.scalar(select(Category.id).where(Category.code == "other"))
            minor_id = db.scalar(select(Subcategory.id).where(Subcategory.code == "snacks"))
            templates = [ItemTemplate(name="分類済みの確認用ひな形", category_id=category_id, subcategory_id=minor_id),
                         ItemTemplate(name="ジャム", category_id=category_id)]
            db.add_all(templates)
            db.flush()
            template_ids = [item.id for item in templates]
            db.commit()

        def cleanup():
            with Session(self.engine) as db:
                db.execute(delete(ItemTemplate).where(ItemTemplate.id.in_(template_ids)))
                db.commit()

        self.addCleanup(cleanup)
        for tid, minor, custom in ((template_ids[0], "snacks", None), (template_ids[1], None, "ジャム")):
            payload = count_payload(name="ジャム" if minor is None else "利用者が修正した商品名",
                                    category_major_code="other", category_minor_code=minor,
                                    category_major_custom=custom, input_method="template", template_id=str(tid))
            if custom is None:
                payload.pop("category_major_custom")
            response = self.request("POST", json=payload)
            self.assertEqual(response.status_code, 201, response.text)
            item = response.json()
            self.assertEqual((item["category_minor_code"], item["category_major_custom"]), (minor, custom))
            self.assertEqual((item["input_method"], item["template_id"]), ("template", str(tid)))
            self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)
            if minor is None:
                # The UI supplies a custom name. Neither product nor template name is a server fallback.
                for omit in (False, True):
                    invalid = {**payload, "category_major_custom": None}
                    if omit:
                        invalid.pop("category_major_custom")
                    rejected = self.request("POST", json=invalid)
                    self.assertEqual(rejected.status_code, 422, rejected.text)
                    self.assertEqual(rejected.json()["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(len(self.request("GET").json()["items"]), 2)

    def test_other_patch_validates_merged_minor_custom_and_major(self):
        item = self.create_item(category_major_code="other", category_minor_code="snacks")
        cases = (
            ({"quantity": 4}, 200),
            ({"category_minor_code": None}, 422),
            ({"category_minor_code": None, "category_major_custom": "ジャム"}, 200),
            ({"category_major_custom": None}, 422),
            ({"category_minor_code": "nutrition_supplements", "category_major_custom": None}, 200),
            ({"category_major_code": "fish"}, 422),
            ({"category_major_code": "fish", "category_minor_code": "canned_fish_in_oil"}, 200),
            ({"category_major_code": "other", "category_minor_code": "snacks"}, 200),
            ({"category_major_custom": "任意の分類"}, 200),
            ({"quantity": 2}, 200),
            ({"category_major_code": "fish", "category_minor_code": "canned_fish_in_oil"}, 422),
            ({"category_major_custom": None}, 200),
        )
        for changes, status in cases:
            with self.subTest(changes=changes):
                response = self.patch_item(item, **changes)
                self.assertEqual(response.status_code, status, response.text)
                if status == 200:
                    self.assertEqual(response.json(), {**item, **changes, "version": item["version"] + 1})
                    item = response.json()
                else:
                    self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
                self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)
                self.assertEqual(self.request("GET").json(), {"items": [item]})

    def test_other_invalid_master_or_custom_never_changes_db(self):
        invalid = (
            ({"category_minor_code": "not_registered"}, "category_minor_code"),
            ({"category_minor_code": "canned_fish_in_oil"}, "category_minor_code"),
            ({"category_minor_code": "canned_fish_in_oil", "category_major_custom": "任意"}, "category_minor_code"),
            ({"category_minor_code": None}, None),
            ({"category_major_custom": ""}, "category_major_custom"),
            ({"category_major_custom": " \u3000"}, "category_major_custom"),
            ({"category_major_custom": "あ" * 21}, "category_major_custom"),
            ({"category_major_code": "fish", "category_minor_code": "canned_fish_in_oil",
              "category_major_custom": "任意"}, None),
        )
        for changes, field in invalid:
            response = self.request("POST", json=count_payload(category_major_code="other",
                                    category_minor_code="snacks") | changes)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
            if field is not None:
                self.assertEqual(response.json()["error"]["details"][0]["field"], field)
        self.assertEqual(self.request("GET").json(), {"items": []})
        item = self.create_item(category_major_code="other", category_minor_code="snacks")
        for changes, field in invalid:
            response = self.patch_item(item, **changes)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
            if field is not None:
                self.assertEqual(response.json()["error"]["details"][0]["field"], field)
            self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)

    def test_other_still_requires_auth_initialization_and_household_scope(self):
        payload = count_payload(category_major_code="other", category_minor_code="snacks")
        self.assertEqual(self.client.post("/v1/stocks", json=payload).status_code, 401)
        uninitialized = self.request("POST", token="new", json=payload)
        self.assertEqual(uninitialized.status_code, 404, uninitialized.text)
        self.assertEqual(uninitialized.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
        item = self.create_item(**payload)
        path = "/v1/stocks/" + item["id"]
        for method, kwargs in (("GET", {}), ("PATCH", {"json": {"expected_version": 1, "quantity": 8}})):
            response = self.request(method, path, token="b", **kwargs)
            self.assertEqual(response.status_code, 404, response.text)
            self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        self.assertEqual(self.request("GET", token="b").json(), {"items": []})
        self.assertEqual(self.request("GET", path).json(), item)

    def test_other_null_expiry_replenishment_and_source_version_regressions(self):
        for make, empty, replenish in (
            (count_payload, {"quantity": 0}, {"quantity": 1}),
            (bulk_payload, {"remaining_level": "empty"}, {"remaining_level": "full"}),
        ):
            with self.subTest(quantity_type=make()["quantity_type"]):
                payload = make(category_major_code="other", category_minor_code="snacks", input_method="photo",
                               expires_on=None, expiry_precision=None, expiry_type=None, **empty)
                payload.pop("category_major_custom")
                response = self.request("POST", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                item = response.json()
                self.assertEqual(self.patch_item(item, **replenish).status_code, 422)
                updated = self.patch_item(item, **replenish, expires_on="2028-02-29",
                                          expiry_precision="month", expiry_type="estimated")
                self.assertEqual(updated.status_code, 200, updated.text)
                body = updated.json()
                self.assertEqual(body, {**item, **replenish, "expires_on": "2028-02-29", "expiry_precision": "month",
                                        "expiry_type": "estimated", "version": 2})
                self.assertEqual(body["input_method"], "photo")
                self.assertEqual(self.patch_item(item, quantity=1).status_code, 409)
                self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), body)

    def test_uninitialized_user_cannot_register(self):
        response = self.request("POST", token="new", json=count_payload())
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
        self.assertEqual(self.request("GET").json(), {"items": []})

    def test_commit_failure_rolls_back_the_insert(self):
        from sqlalchemy.exc import OperationalError
        from sqlalchemy.orm import Session

        with mock.patch.object(Session, "commit", side_effect=OperationalError(
            "INSERT INTO stock_items", {}, Exception("private connection detail"),
        )):
            response = self.request("POST", json=count_payload())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
        self.assertNotIn("INSERT", response.text)
        self.assertNotIn("private connection detail", response.text)
        self.assertEqual(self.request("GET").json(), {"items": []})
        self.assertEqual(self.request("POST", json=count_payload()).status_code, 201)

    def test_scalar_invalid_input_is_not_saved(self):
        for changes in ({"quantity": -1}, {"expires_on": "2027-07-30"},
                        {"content_amount": 70.125, "content_unit": "g"}, {"household_id": "1"}):
            response = self.request("POST", json=count_payload(**changes))
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.request("GET").json(), {"items": []})

    def create_item(self, **changes):
        response = self.request("POST", json=count_payload(**changes))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def patch_item(self, item, **changes):
        return self.request("PATCH", "/v1/stocks/" + item["id"],
                            json={"expected_version": item["version"], **changes})

    def test_patch_persists_merged_state_and_increments_version(self):
        item = self.create_item(content_amount=70, content_unit="g", storage_location_code="pantry")
        for quantity in (0, 999):
            response = self.patch_item(item, quantity=quantity, name="編集した缶詰")
            self.assertEqual(response.status_code, 200, response.text)
            updated = response.json()
            self.assertEqual(updated, {**item, "quantity": quantity, "name": "編集した缶詰",
                                       "version": item["version"] + 1})
            self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), updated)
            self.assertEqual(self.request("GET").json(), {"items": [updated]})
            item = updated

    def test_patch_clears_nullable_fields_and_preserves_omitted_fields(self):
        item = self.create_item(content_amount=70, content_unit="g", storage_location_code="pantry")
        response = self.patch_item(item, category_minor_code=None, storage_location_code=None,
                                   expiry_type=None, content_amount=None, content_unit=None)
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        for key in ("category_minor_code", "storage_location_code", "expiry_type", "content_amount", "content_unit"):
            self.assertIsNone(updated[key], key)
        self.assertEqual(updated["quantity"], item["quantity"])
        self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), updated)

    def test_patch_switches_modes_clears_old_fields_and_keeps_empty_bulk(self):
        item = self.create_item()
        for changes, expected in (
            ({"quantity_type": "bulk", "remaining_level": "half"},
             {"quantity_type": "bulk", "quantity": None, "unit_code": None, "remaining_level": "half"}),
            ({"remaining_level": "empty"}, {"remaining_level": "empty"}),
            ({"quantity_type": "count", "quantity": 0, "unit_code": "bag"},
             {"quantity_type": "count", "quantity": 0, "unit_code": "bag", "remaining_level": None}),
        ):
            response = self.patch_item(item, **changes)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {**item, **expected, "version": item["version"] + 1})
            item = response.json()
            self.assertEqual(self.request("GET").json()["items"], [item])

    def test_patch_full_state_validation_rejects_without_changing_db(self):
        item = self.create_item(content_amount=70, content_unit="g")
        for changes in ({"remaining_level": "half"}, {"quantity_type": "bulk"},
                        {"expires_on": "2027-07-15"}, {"category_major_code": "other"},
                        {"category_major_custom": "勝手な分類"}, {"content_unit": None},
                        {"content_amount": None}):
            with self.subTest(changes=changes):
                response = self.patch_item(item, **changes)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")
                self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)
        response = self.patch_item(item, content_amount=80)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["content_unit"], "g")
        empty = self.create_item()
        self.assertEqual(self.patch_item(empty, content_amount=80).status_code, 422)

    def test_patch_validates_all_master_codes_and_changed_parent(self):
        item = self.create_item()
        for field in ("category_major_code", "category_minor_code", "unit_code", "storage_location_code"):
            response = self.patch_item(item, **{field: "not_registered"})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["details"][0]["field"], field)
        for changes in ({"category_minor_code": "dried_noodles"}, {"category_major_code": "staple"}):
            response = self.patch_item(item, **changes)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["error"]["details"][0]["field"], "category_minor_code")
        self.assertEqual(self.request("GET", "/v1/stocks/" + item["id"]).json(), item)
        response = self.patch_item(item, category_major_code="staple", category_minor_code="dried_noodles")
        self.assertEqual(response.status_code, 200, response.text)

    def test_patch_other_category_transition_requires_explicit_custom_clear(self):
        item = self.create_item()
        response = self.patch_item(item, category_major_code="other", category_major_custom="非常食", category_minor_code=None)
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()
        self.assertEqual(self.patch_item(item, category_major_custom=None).status_code, 422)
        self.assertEqual(self.patch_item(item, category_major_code="fish").status_code, 422)
        response = self.patch_item(item, category_major_code="fish", category_major_custom=None)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["category_major_custom"])

    def test_patch_expiry_use_by_and_month_end_update_reorders_list(self):
        later = self.create_item(expires_on="2028-01-31")
        earlier = self.create_item(expires_on="2027-01-31")
        response = self.patch_item(later, expires_on="2024-02-29", expiry_type="use_by")
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertEqual(updated["expiry_type"], "use_by")
        self.assertEqual(self.request("GET").json()["items"], [updated, earlier])
        response = self.patch_item(updated, expiry_precision="day", expires_on="2024-02-15")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.patch_item(response.json(), expiry_precision="month").status_code, 422)

    def test_patch_stale_version_is_409_and_does_not_overwrite(self):
        item = self.create_item()
        response = self.patch_item(item, quantity=2)
        self.assertEqual(response.status_code, 200, response.text)
        for version in (1, 99):
            conflict = self.patch_item(item, expected_version=version, quantity=9)
            self.assertEqual(conflict.status_code, 409, conflict.text)
            self.assertEqual(conflict.json()["error"]["code"], "STOCK_CONFLICT")
        self.assertEqual(self.request("GET").json()["items"], [response.json()])

    def test_mutations_hide_other_households_and_nonexistent_ids(self):
        item = self.create_item()
        for method in ("PATCH", "DELETE"):
            for stock_id in (item["id"], "9223372036854775807", "9" * 100):
                response = self.request(method, "/v1/stocks/" + stock_id, token="b",
                                        json={"expected_version": 99, "quantity": 1})
                self.assertEqual(response.status_code, 404, response.text)
                self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")
            response = self.request(method, "/v1/stocks/9223372036854775807",
                                    json={"expected_version": 1, "quantity": 1})
            self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.request("GET").json(), {"items": [item]})

    def test_patch_target_deleted_after_snapshot_is_404(self):
        from sqlalchemy import delete
        from sqlalchemy.orm import Session
        from models import StockItem
        from services.stock_service import StockService

        item = self.create_item()
        original = StockService.get_stock

        def delete_after_snapshot(service, household_id, stock_id):
            result = original(service, household_id, stock_id)
            if result is not None:
                with Session(self.engine) as db:
                    db.execute(delete(StockItem).where(StockItem.id == int(stock_id)))
                    db.commit()
            return result

        with mock.patch.object(StockService, "get_stock", autospec=True, side_effect=delete_after_snapshot):
            response = self.patch_item(item, quantity=1)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        self.assertEqual(self.request("GET").json(), {"items": []})

    def test_delete_physically_removes_only_requested_stock_and_repeat_is_404(self):
        from sqlalchemy.orm import Session
        from models import StockItem

        item = self.create_item()
        kept = self.create_item(name="残す在庫")
        path = "/v1/stocks/" + item["id"]
        response = self.request("DELETE", path)
        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(response.content, b"")
        with Session(self.engine) as db:
            self.assertIsNone(db.get(StockItem, int(item["id"])))
        self.assertEqual(self.request("GET").json(), {"items": [kept]})
        self.assertEqual(self.request("GET", path).status_code, 404)
        self.assertEqual(self.request("DELETE", path).status_code, 404)

    def test_mutation_commit_failures_roll_back_update_and_delete(self):
        from sqlalchemy.exc import OperationalError
        from sqlalchemy.orm import Session

        item = self.create_item()
        for method in ("PATCH", "DELETE"):
            with mock.patch.object(Session, "commit", side_effect=OperationalError(
                "private SQL", {}, Exception("private connection"),
            )):
                response = self.request(method, "/v1/stocks/" + item["id"],
                                        json={"expected_version": 1, "quantity": 9})
            self.assertEqual(response.status_code, 500, response.text)
            self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")
            self.assertNotIn("private", response.text)
            self.assertEqual(self.request("GET").json(), {"items": [item]})

    def test_simultaneous_patch_with_same_snapshot_allows_only_one_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, local
        from sqlalchemy.orm import Session
        from core.errors import ApiException
        from schemas.stock import StockPatchRequest
        from services.stock_service import StockService

        item = self.create_item()
        barrier = Barrier(2, timeout=10)
        state = local()
        original = StockService.get_stock

        def read_snapshot(service, household_id, stock_id):
            result = original(service, household_id, stock_id)
            if not getattr(state, "read", False):
                state.read = True
                barrier.wait()
            return result

        def write(quantity):
            with Session(self.engine) as db:
                try:
                    result = StockService(db).patch(self.a.household_id, item["id"],
                        StockPatchRequest(expected_version=1, quantity=quantity))
                    return 200, result.quantity
                except ApiException as exc:
                    return exc.status_code, exc.code

        with mock.patch.object(StockService, "get_stock", autospec=True, side_effect=read_snapshot):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(write, (0, 999)))
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        self.assertIn((409, "STOCK_CONFLICT"), results)
        final = self.request("GET", "/v1/stocks/" + item["id"]).json()
        self.assertEqual(final["version"], 2)
        self.assertEqual(final["quantity"], next(value for status, value in results if status == 200))


if __name__ == "__main__":
    unittest.main()
