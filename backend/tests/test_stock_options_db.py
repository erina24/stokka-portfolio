"""Shared master service and main.app HTTP reads against disposable PostgreSQL.

TEST_DATABASE_URL is opt-in. Existing full-suite migration tests rebuild its
tables, so never point it at a development or production database.
"""

from contextlib import contextmanager
from datetime import date
import os
from pathlib import Path
import unittest
from unittest import mock

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from models import Category, Household, StockItem, StorageLocation, Subcategory, Unit, User
from services.stock_options_service import StockOptionsService


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StockOptionsDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config

        cls.engine = create_engine(make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg"))
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with mock.patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            command.upgrade(config, "head")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.db = Session(self.engine, autoflush=False, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.service = StockOptionsService(self.db)

    def test_db_masters_are_returned_with_labels_and_joined_parent_codes(self):
        result = self.service.get_options().model_dump()
        for model, group in ((Category, "major_categories"), (Unit, "units"),
                             (StorageLocation, "storage_locations")):
            rows = self.db.scalars(select(model).order_by(model.sort_order, model.id)).all()
            self.assertTrue(rows, group)
            self.assertEqual(result[group], [{"code": row.code, "label": row.name} for row in rows])
        minors = self.db.scalars(select(Subcategory).order_by(Subcategory.sort_order, Subcategory.id)).all()
        self.assertTrue(minors)
        self.assertEqual(result["minor_categories"], [
            {"code": row.code, "label": row.name, "major_code": self.db.get(Category, row.category_id).code}
            for row in minors
        ])

    def test_all_four_arrays_use_sort_order_then_id(self):
        for model, group in ((Category, "major_categories"), (Unit, "units"),
                             (StorageLocation, "storage_locations"), (Subcategory, "minor_categories")):
            parent_id = self.db.scalar(select(Category.id).order_by(Category.id))
            added = []
            for code, order in (("z_new", -1), ("a_new", -2), ("m_new", -1)):
                kwargs = {"category_id": parent_id} if model is Subcategory else {}
                row = model(code=code, name="追加選択肢", sort_order=order, **kwargs)
                self.db.add(row)
                added.append(row)
            self.db.flush()
            expected = [row.code for row in sorted(added, key=lambda row: (row.sort_order, row.id))]
            with self.subTest(group=group):
                actual = self.service.get_options().model_dump()[group]
                self.assertEqual([row["code"] for row in actual[:3]], expected)

    def test_added_renamed_and_reparented_masters_are_visible_on_next_read(self):
        before = self.service.get_options()
        category = Category(code="future_major", name="追加大分類", sort_order=1000)
        next_parent = Category(code="next_parent", name="移動先", sort_order=1001)
        self.db.add_all([category, next_parent])
        self.db.flush()
        minor = Subcategory(code="future_minor", name="追加小分類", category_id=category.id, sort_order=1000)
        unit = Unit(code="future_unit", name="追加単位", sort_order=1000)
        location = StorageLocation(code="future_place", name="追加場所", sort_order=1000)
        self.db.add_all([minor, unit, location])
        self.db.flush()
        added = self.service.get_options()
        self.assertEqual(len(added.major_categories), len(before.major_categories) + 2)
        self.assertEqual(len(added.minor_categories), len(before.minor_categories) + 1)
        self.assertIn({"code": minor.code, "label": minor.name, "major_code": category.code},
                      added.model_dump()["minor_categories"])

        next_parent.code, next_parent.name = "renamed_major", "変更後大分類"
        minor.code, minor.name, minor.category_id = "renamed_minor", "変更後小分類", next_parent.id
        unit.name, location.name = "変更後単位", "変更後場所"
        self.db.flush()
        changed = self.service.get_options().model_dump()
        self.assertIn({"code": "renamed_major", "label": "変更後大分類"}, changed["major_categories"])
        self.assertIn({"code": "renamed_minor", "label": "変更後小分類", "major_code": "renamed_major"},
                      changed["minor_categories"])
        self.assertNotIn("future_minor", [row["code"] for row in changed["minor_categories"]])
        self.assertIn({"code": "future_unit", "label": "変更後単位"}, changed["units"])
        self.assertIn({"code": "future_place", "label": "変更後場所"}, changed["storage_locations"])

    def test_households_and_their_stock_do_not_change_or_leak_into_shared_options(self):
        before = self.service.get_options().model_dump()
        category = self.db.scalar(select(Category).order_by(Category.id))
        unit = self.db.scalar(select(Unit).order_by(Unit.id))
        households = [Household(), Household()]
        self.db.add_all(households)
        self.db.flush()
        for i, household in enumerate(households):
            self.db.add(User(firebase_uid=f"options-test-user-{i}", household_id=household.id))
            self.db.add(StockItem(
                household_id=household.id, name=f"家庭{i}専用在庫", category_id=category.id,
                quantity_type="count", quantity=i + 1, unit_id=unit.id, expires_on=date(2027, 1, 1),
            ))
        self.db.flush()
        self.assertEqual(StockOptionsService(self.db).get_options().model_dump(), before)
        quantities = self.db.scalars(select(StockItem.quantity).where(
            StockItem.household_id.in_([household.id for household in households]),
        ).order_by(StockItem.quantity)).all()
        self.assertEqual(quantities, [1, 2])
        self.assertNotIn("家庭0専用在庫", str(before))
        self.assertNotIn("家庭1専用在庫", str(before))

    def test_get_options_issues_only_selects_and_keeps_no_pending_writes(self):
        from sqlalchemy import event

        statements = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            self.service.get_options()
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertTrue(statements)
        self.assertTrue(all(statement.lstrip().upper().startswith("SELECT ") for statement in statements))
        self.assertFalse(self.db.new or self.db.dirty or self.db.deleted)
        self.assertGreater(self.db.scalar(select(func.count()).select_from(Category)), 0)

    @contextmanager
    def http_client(self):
        from fastapi.testclient import TestClient
        from core import auth
        from tests.test_stock_options_http import get_db, main

        with mock.patch.dict(main.app.dependency_overrides, {get_db: lambda: self.db}, clear=True), \
                mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": "options-http-" + token}):
            with TestClient(main.app, raise_server_exceptions=False) as client:
                yield client

    def test_main_app_reads_real_masters_before_household_initialization(self):
        before = self.service.get_options().model_dump()
        users_before = self.db.scalar(select(func.count()).select_from(User))
        households_before = self.db.scalar(select(func.count()).select_from(Household))
        with self.http_client() as client:
            headers = {"Authorization": "Bearer uninitialized"}
            me = client.get("/v1/me", headers=headers)
            self.assertEqual(me.status_code, 404, me.text)
            self.assertEqual(me.json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
            response = client.get("/v1/stock-options", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), before)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(User)), users_before)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(Household)), households_before)

    def test_main_app_returns_same_shared_options_to_different_households(self):
        expected = self.service.get_options().model_dump()
        category = self.db.scalar(select(Category).order_by(Category.id))
        unit = self.db.scalar(select(Unit).order_by(Unit.id))
        households = [Household(), Household()]
        self.db.add_all(households)
        self.db.flush()
        for token, household in zip(("a", "b"), households):
            self.db.add(User(firebase_uid="options-http-" + token, household_id=household.id))
            self.db.add(StockItem(
                household_id=household.id, name="家庭専用在庫" + token,
                category_id=category.id, quantity_type="count", quantity=1,
                unit_id=unit.id, expires_on=date(2027, 1, 1),
            ))
        self.db.flush()
        with self.http_client() as client:
            for token, household in zip(("a", "b"), households):
                headers = {"Authorization": "Bearer " + token}
                self.assertEqual(client.get("/v1/me", headers=headers).json()["household_id"], str(household.id))
                response = client.get("/v1/stock-options", headers=headers)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), expected)
                self.assertNotIn("家庭専用在庫", response.text)

    def test_next_http_request_reflects_master_changes_committed_by_another_session(self):
        from sqlalchemy import delete
        from tests.test_stock_options_http import get_db, main

        with Session(self.engine) as writer:
            category = Category(code="http_commit_major", name="変更前大分類", sort_order=1000)
            writer.add(category)
            writer.flush()
            minor = Subcategory(code="http_commit_minor", name="変更前小分類",
                                category_id=category.id, sort_order=1000)
            unit = Unit(code="http_commit_unit", name="変更前単位", sort_order=1000)
            location = StorageLocation(code="http_commit_place", name="変更前場所", sort_order=1000)
            writer.add_all([minor, unit, location])
            writer.flush()
            fixtures = ((Subcategory, minor.id), (Category, category.id),
                        (Unit, unit.id), (StorageLocation, location.id))

            def remove_committed_fixtures():
                with Session(self.engine) as cleanup:
                    for model, row_id in fixtures:
                        cleanup.execute(delete(model).where(model.id == row_id))
                    cleanup.commit()

            self.addCleanup(remove_committed_fixtures)
            writer.commit()

        readers = []

        def fresh_request_db():
            with Session(self.engine, autoflush=False, expire_on_commit=False) as reader:
                readers.append(reader)
                yield reader

        with self.http_client() as client, mock.patch.dict(main.app.dependency_overrides, {get_db: fresh_request_db}):
            headers = {"Authorization": "Bearer uninitialized"}
            first = client.get("/v1/stock-options", headers=headers)
            self.assertEqual(first.status_code, 200, first.text)
            before = first.json()
            self.assertIn({"code": "http_commit_major", "label": "変更前大分類"}, before["major_categories"])
            self.assertIn({"code": "http_commit_minor", "label": "変更前小分類", "major_code": "http_commit_major"},
                          before["minor_categories"])
            self.assertIn({"code": "http_commit_unit", "label": "変更前単位"}, before["units"])
            self.assertIn({"code": "http_commit_place", "label": "変更前場所"}, before["storage_locations"])

            # Use a separate transaction and commit before the next HTTP request.
            with Session(self.engine) as updater:
                changed_category = updater.get(Category, fixtures[1][1])
                changed_category.code, changed_category.name = "http_updated_major", "変更後大分類"
                changed_minor = updater.get(Subcategory, fixtures[0][1])
                changed_minor.code, changed_minor.name = "http_updated_minor", "変更後小分類"
                changed_unit = updater.get(Unit, fixtures[2][1])
                changed_unit.name = "変更後単位"
                changed_location = updater.get(StorageLocation, fixtures[3][1])
                changed_location.name = "変更後場所"
                for row in (changed_category, changed_minor, changed_unit, changed_location):
                    row.sort_order = -10
                updater.commit()

            second = client.get("/v1/stock-options", headers=headers)
            self.assertEqual(second.status_code, 200, second.text)
            after = second.json()
            self.assertEqual(after["major_categories"][0], {"code": "http_updated_major", "label": "変更後大分類"})
            self.assertEqual(after["minor_categories"][0], {
                "code": "http_updated_minor", "label": "変更後小分類", "major_code": "http_updated_major",
            })
            self.assertEqual(after["units"][0], {"code": "http_commit_unit", "label": "変更後単位"})
            self.assertEqual(after["storage_locations"][0], {"code": "http_commit_place", "label": "変更後場所"})
            self.assertNotIn("http_commit_major", [row["code"] for row in after["major_categories"]])
            self.assertNotIn("http_commit_minor", [row["code"] for row in after["minor_categories"]])

        self.assertEqual(len(readers), 2)
        self.assertIsNot(readers[0], readers[1])

    def test_main_app_handles_db_query_failure_with_common_safe_500(self):
        from sqlalchemy.exc import OperationalError
        from core.errors import INTERNAL_SERVER_ERROR_MESSAGE

        with self.http_client() as client, mock.patch.object(self.db, "execute", side_effect=OperationalError(
            "test private query", {}, Exception("test private DB address"),
        )):
            response = client.get("/v1/stock-options", headers={"Authorization": "Bearer uninitialized"})
        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(response.json(), {"error": {
            "code": "INTERNAL_SERVER_ERROR", "message": INTERNAL_SERVER_ERROR_MESSAGE, "details": [],
        }})
        self.assertNotIn("test private", response.text)


if __name__ == "__main__":
    unittest.main()
