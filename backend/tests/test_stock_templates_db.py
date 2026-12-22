"""Template reads on disposable PostgreSQL; fixtures are rolled back or cleaned up.

TEST_DATABASE_URL must point to a disposable test DB: full-suite migration
tests recreate its tables. No development DB or real Firebase connection.
"""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from sqlalchemy import create_engine, delete, event, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from models import Category, Household, ItemTemplate, StockItem, StockpileGroup, Subcategory, Unit, User
from services.stock_templates_service import StockTemplatesService


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class StockTemplatesDatabaseTests(unittest.TestCase):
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
        # Only the disposable test DB, within this test's rolled-back transaction.
        self.db.execute(delete(ItemTemplate))
        self.category = self.db.scalar(select(Category).where(Category.code == "staple"))
        self.minor = self.db.scalar(select(Subcategory).where(Subcategory.code == "dried_noodles"))
        self.unit = self.db.scalar(select(Unit).where(Unit.code == "bag"))
        self.service = StockTemplatesService(self.db)

    def add_template(self, **changes):
        values = {
            "name": "テスト専用食品", "category_id": self.category.id,
            "subcategory_id": self.minor.id, "unit_id": self.unit.id,
            "content_amount": Decimal("70.25"), "content_unit": "g", **changes,
        }
        item = ItemTemplate(**values)
        self.db.add(item)
        self.db.flush()
        return item

    def test_empty_database_returns_empty_items(self):
        self.assertEqual(self.service.list_templates().model_dump(), {"items": []})

    def test_real_foreign_keys_become_current_master_codes(self):
        item = self.add_template()
        group = self.db.get(StockpileGroup, self.minor.stockpile_group_code)
        result = self.service.list_templates().model_dump(mode="json")
        self.assertEqual(result, {"items": [{
            "template_id": str(item.id), "name": item.name, "category_major_code": self.category.code,
            "category_minor_code": self.minor.code, "unit_code": self.unit.code,
            "stockpile_group_code": group.code, "stockpile_group_name": group.name,
            "quantity_type": "count", "is_recommended": False,
            "content_amount": 70.25, "content_unit": "g",
        }]})

    def test_ml_template_is_read_from_database_as_a_json_number(self):
        category = self.db.scalar(select(Category).where(Category.code == "drinks"))
        minor = self.db.scalar(select(Subcategory).where(Subcategory.code == "drinking_water"))
        group = self.db.get(StockpileGroup, minor.stockpile_group_code)
        unit = self.db.scalar(select(Unit).where(Unit.code == "bottle"))
        item = self.add_template(name="テスト専用の水", category_id=category.id,
                                 subcategory_id=minor.id, unit_id=unit.id,
                                 content_amount=Decimal("2000.00"), content_unit="ml")
        template_id = str(item.id)
        # Expire ORM values so the service reads the stored numeric value.
        self.db.expire_all()
        result = json.loads(self.service.list_templates().model_dump_json())["items"]
        self.assertEqual(result, [{
            "template_id": template_id, "name": "テスト専用の水", "category_major_code": "drinks",
            "category_minor_code": "drinking_water", "unit_code": "bottle",
            "stockpile_group_code": group.code, "stockpile_group_name": group.name,
            "quantity_type": "count", "is_recommended": False,
            "content_amount": 2000.0, "content_unit": "ml",
        }])
        self.assertIs(type(result[0]["content_amount"]), float)

    def test_minimum_content_amount_survives_database_read_and_json_serialization(self):
        item = self.add_template(content_amount=Decimal("0.01"), content_unit="g")
        template_id = str(item.id)
        self.db.expire_all()
        result = json.loads(self.service.list_templates().model_dump_json())["items"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["template_id"], template_id)
        self.assertIs(type(result[0]["content_amount"]), float)
        self.assertEqual(result[0]["content_amount"], 0.01)
        self.assertEqual(result[0]["content_unit"], "g")

    def test_nullable_relations_content_and_bulk_are_not_dropped_or_defaulted(self):
        item = self.add_template(subcategory_id=None, unit_id=None, quantity_type="bulk",
                                 content_amount=None, content_unit=None)
        payload = self.service.list_templates().model_dump(mode="json")["items"][0]
        self.assertEqual(payload["template_id"], str(item.id))
        for field in ("category_minor_code", "unit_code", "content_amount", "content_unit"):
            self.assertIsNone(payload[field], field)
        self.assertEqual(payload["quantity_type"], "bulk")
        self.assertIs(payload["is_recommended"], False)

    def test_management_type_and_recommendation_come_from_each_db_row(self):
        first = self.add_template(name="普通の食品", quantity_type="count", is_recommended=False)
        second = self.add_template(name="別の食品", quantity_type="bulk", is_recommended=True)
        self.db.expire_all()
        payload = self.service.list_templates().model_dump(mode="json")["items"]
        self.assertEqual([(row["template_id"], row["quantity_type"], row["is_recommended"]) for row in payload],
                         [(str(first.id), "count", False), (str(second.id), "bulk", True)])

    def test_sort_order_then_id_is_stable(self):
        items = [self.add_template(name=name, sort_order=order)
                 for name, order in (("後ろ", 2), ("先頭", -1), ("同順", -1))]
        expected = [str(item.id) for item in sorted(items, key=lambda item: (item.sort_order, item.id))]
        self.assertEqual([item.template_id for item in self.service.list_templates().items], expected)

    def test_group_join_keeps_ungrouped_and_missing_subcategory_items_in_template_order(self):
        group = StockpileGroup(code="template_group", name="テスト備蓄群", daily_amount=1,
                               amount_unit="meal", sort_order=-100)
        self.db.add(group)
        self.db.flush()
        grouped = Subcategory(code="template_grouped", name="グループあり", category_id=self.category.id,
                              stockpile_group_code=group.code)
        ungrouped = Subcategory(code="template_ungrouped", name="グループなし", category_id=self.category.id)
        self.db.add_all([grouped, ungrouped])
        self.db.flush()
        first = self.add_template(subcategory_id=None, sort_order=-1)
        second = self.add_template(subcategory_id=ungrouped.id, sort_order=0)
        third = self.add_template(subcategory_id=grouped.id, sort_order=0)
        fourth = self.add_template(subcategory_id=grouped.id, sort_order=1,
                                   quantity_type="bulk", unit_id=None, content_amount=None, content_unit=None)
        with self.http_client() as client:
            response = client.get("/v1/stock-templates", headers={"Authorization": "Bearer new"})
        self.assertEqual(response.status_code, 200, response.text)
        items = response.json()["items"]
        self.assertEqual([item["template_id"] for item in items],
                         [str(item.id) for item in (first, second, third, fourth)])
        for item, expected in zip(items, ((None, None), (None, None), (group.code, group.name), (group.code, group.name))):
            self.assertEqual((item["stockpile_group_code"], item["stockpile_group_name"]), expected)
        self.assertIsNone(items[0]["category_minor_code"])
        self.assertEqual(items[1]["category_minor_code"], ungrouped.code)
        self.assertEqual(items[2]["category_minor_code"], grouped.code)
        self.assertEqual(items[3]["quantity_type"], "bulk")
        self.assertIsNone(items[3]["content_amount"])

    def test_next_http_request_reads_committed_group_name_mapping_and_null_changes(self):
        from tests.test_stock_templates_http import get_db, main

        with Session(self.engine) as writer:
            groups = [StockpileGroup(code=code, name=name, daily_amount=1, amount_unit="meal")
                      for code, name in (("template_group_a", "変更前備蓄群"), ("template_group_b", "別の備蓄群"))]
            writer.add_all(groups)
            writer.flush()
            minor = Subcategory(code="template_group_minor", name="変更用小分類", category_id=self.category.id,
                                stockpile_group_code=groups[0].code)
            writer.add(minor)
            writer.flush()
            item = ItemTemplate(name="グループ変更用食品", category_id=self.category.id, subcategory_id=minor.id,
                                quantity_type="count", unit_id=self.unit.id)
            writer.add(item)
            writer.flush()
            template_id, minor_id = item.id, minor.id
            group_codes = [group.code for group in groups]

            def remove_committed_fixture():
                with Session(self.engine) as cleanup:
                    cleanup.execute(delete(ItemTemplate).where(ItemTemplate.id == template_id))
                    cleanup.execute(delete(Subcategory).where(Subcategory.id == minor_id))
                    cleanup.execute(delete(StockpileGroup).where(StockpileGroup.code.in_(group_codes)))
                    cleanup.commit()

            self.addCleanup(remove_committed_fixture)
            writer.commit()

        readers = []

        def fresh_request_db():
            with Session(self.engine) as reader:
                readers.append(reader)
                yield reader

        with self.http_client() as client, mock.patch.dict(main.app.dependency_overrides, {get_db: fresh_request_db}):
            def read_item():
                response = client.get("/v1/stock-templates", headers={"Authorization": "Bearer new"})
                self.assertEqual(response.status_code, 200, response.text)
                return next(row for row in response.json()["items"] if row["template_id"] == str(template_id))

            before = read_item()
            self.assertEqual((before["stockpile_group_code"], before["stockpile_group_name"]),
                             (group_codes[0], "変更前備蓄群"))
            for operation, expected in (
                ("rename", (group_codes[0], "変更後備蓄群")),
                ("remap", (group_codes[1], "別の備蓄群")),
                ("clear", (None, None)),
            ):
                with Session(self.engine) as updater:
                    if operation == "rename":
                        updater.get(StockpileGroup, group_codes[0]).name = "変更後備蓄群"
                    else:
                        updater.get(Subcategory, minor_id).stockpile_group_code = group_codes[1] if operation == "remap" else None
                    updater.commit()
                changed = read_item()
                self.assertEqual(changed, {**before, "stockpile_group_code": expected[0], "stockpile_group_name": expected[1]})
        self.assertEqual(len(readers), 4)
        self.assertEqual(len({id(reader) for reader in readers}), 4)

    def test_new_master_codes_and_edits_are_read_without_fixed_categories_or_cache(self):
        parent = Category(code="template_future", name="将来大分類")
        unit = Unit(code="template_unit", name="将来単位")
        self.db.add_all([parent, unit])
        self.db.flush()
        minor = Subcategory(code="template_minor", name="将来小分類", category_id=parent.id)
        self.db.add(minor)
        self.db.flush()
        item = self.add_template(category_id=parent.id, subcategory_id=minor.id, unit_id=unit.id)
        payload = self.service.list_templates().items[0]
        self.assertEqual((payload.category_major_code, payload.category_minor_code, payload.unit_code),
                         (parent.code, minor.code, unit.code))
        parent.code, minor.code, unit.code, item.name = "renamed_parent", "renamed_minor", "renamed_unit", "変更後食品"
        self.db.flush()
        changed = self.service.list_templates().items[0]
        self.assertEqual((changed.category_major_code, changed.category_minor_code, changed.unit_code, changed.name),
                         ("renamed_parent", "renamed_minor", "renamed_unit", "変更後食品"))

    def test_mismatched_major_and_minor_do_not_become_valid_form_defaults(self):
        other = self.db.scalar(select(Category).where(Category.code == "fish"))
        self.add_template(category_id=other.id)
        # Existing FK constraints allow this mismatch. Do not silently relabel
        # or drop the template; propagate an internal data-integrity failure.
        with self.assertRaises(ValueError):
            self.service.list_templates()

    def test_read_does_not_create_accounts_or_stocks_or_expose_private_data(self):
        self.add_template()
        households = [Household(), Household()]
        self.db.add_all(households)
        self.db.flush()
        for i, household in enumerate(households):
            self.db.add(User(firebase_uid=f"template-test-{i}", household_id=household.id))
            self.db.add(StockItem(household_id=household.id, name=f"家庭専用在庫{i}",
                                  category_id=self.category.id, quantity_type="count", quantity=i + 1,
                                  unit_id=self.unit.id, expires_on=date(2027, 1, 1)))
        self.db.flush()
        models = (Household, User, StockItem, ItemTemplate)
        before = [self.db.scalar(select(func.count()).select_from(model)) for model in models]
        statements = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            result = self.service.list_templates().model_dump(mode="json")
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertTrue(statements)
        self.assertTrue(all(statement.lstrip().upper().startswith("SELECT ") for statement in statements))
        self.assertNotIn("家庭専用在庫", str(result))
        self.assertNotIn("household_id", str(result))
        self.assertEqual([self.db.scalar(select(func.count()).select_from(model)) for model in models], before)
        self.assertEqual(self.db.scalars(select(StockItem.quantity).where(
            StockItem.household_id.in_([item.id for item in households]),
        ).order_by(StockItem.quantity)).all(), [1, 2])
        self.assertFalse(self.db.new or self.db.dirty or self.db.deleted)

    @contextmanager
    def http_client(self):
        from fastapi.testclient import TestClient
        from core import auth
        from tests.test_stock_templates_http import get_db, main

        with mock.patch.dict(main.app.dependency_overrides, {get_db: lambda: self.db}, clear=True), \
                mock.patch.object(auth, "verify_token", side_effect=lambda token: {"uid": "templates-http-" + token}):
            with TestClient(main.app, raise_server_exceptions=False) as client:
                yield client

    def test_main_app_returns_count_bulk_flags_nulls_and_order_from_db(self):
        self.add_template(name="後ろの食品", sort_order=2, is_recommended=False)
        self.add_template(name="先頭の食品", sort_order=-1, quantity_type="bulk", is_recommended=True,
                          subcategory_id=None, unit_id=None, content_amount=None, content_unit=None)
        with self.http_client() as client:
            response = client.get("/v1/stock-templates", headers={"Authorization": "Bearer new"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), self.service.list_templates().model_dump(mode="json"))
        self.assertEqual([row["quantity_type"] for row in response.json()["items"]], ["bulk", "count"])
        self.assertEqual([row["is_recommended"] for row in response.json()["items"]], [True, False])
        for key in ("category_minor_code", "unit_code", "content_amount", "content_unit"):
            self.assertIsNone(response.json()["items"][0][key])

    def test_main_app_empty_templates_are_200_and_do_not_initialize_household(self):
        before = [self.db.scalar(select(func.count()).select_from(model)) for model in (User, Household, StockItem)]
        with self.http_client() as client:
            headers = {"Authorization": "Bearer not-initialized"}
            self.assertEqual(client.get("/v1/me", headers=headers).json()["error"]["code"], "ACCOUNT_NOT_INITIALIZED")
            response = client.get("/v1/stock-templates", headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": []})
        self.assertEqual([self.db.scalar(select(func.count()).select_from(model))
                          for model in (User, Household, StockItem)], before)

    def test_main_app_shares_templates_without_exposing_household_stocks(self):
        self.add_template(is_recommended=True)
        households = [Household(), Household()]
        self.db.add_all(households)
        self.db.flush()
        for token, household in zip(("a", "b"), households):
            self.db.add(User(firebase_uid="templates-http-" + token, household_id=household.id))
            self.db.add(StockItem(household_id=household.id, name="家庭専用在庫" + token,
                                  category_id=self.category.id, quantity_type="count", quantity=1,
                                  unit_id=self.unit.id, expires_on=date(2027, 1, 1)))
        self.db.flush()
        expected = self.service.list_templates().model_dump(mode="json")
        with self.http_client() as client:
            for token, household in zip(("a", "b"), households):
                headers = {"Authorization": "Bearer " + token}
                self.assertEqual(client.get("/v1/me", headers=headers).json()["household_id"], str(household.id))
                response = client.get("/v1/stock-templates", headers=headers)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), expected)
                self.assertNotIn("家庭専用在庫", response.text)

    def test_main_app_returns_safe_500_on_real_service_db_failure(self):
        from sqlalchemy.exc import OperationalError
        from core.errors import INTERNAL_SERVER_ERROR_MESSAGE

        with self.http_client() as client, mock.patch.object(self.db, "execute", side_effect=OperationalError(
            "private template query", {}, Exception("private DB location"),
        )):
            response = client.get("/v1/stock-templates", headers={"Authorization": "Bearer new"})
        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(response.json(), {"error": {
            "code": "INTERNAL_SERVER_ERROR", "message": INTERNAL_SERVER_ERROR_MESSAGE, "details": [],
        }})
        self.assertNotIn("private", response.text)

    def test_main_app_does_not_hide_inconsistent_classification_as_empty_items(self):
        other = self.db.scalar(select(Category).where(Category.code == "fish"))
        self.add_template(category_id=other.id)
        with self.http_client() as client:
            response = client.get("/v1/stock-templates", headers={"Authorization": "Bearer new"})
        self.assertEqual(response.status_code, 500, response.text)
        self.assertEqual(response.json()["error"]["code"], "INTERNAL_SERVER_ERROR")

    def test_next_http_request_reads_recommendation_changes_committed_in_another_session(self):
        from tests.test_stock_templates_http import get_db, main

        with Session(self.engine) as writer:
            item = ItemTemplate(name="変更前の食品", category_id=self.category.id,
                                quantity_type="count", is_recommended=False, sort_order=1000)
            writer.add(item)
            writer.flush()
            template_id = item.id

            def remove_committed_fixture():
                with Session(self.engine) as cleanup:
                    cleanup.execute(delete(ItemTemplate).where(ItemTemplate.id == template_id))
                    cleanup.commit()

            self.addCleanup(remove_committed_fixture)
            writer.commit()

        readers = []

        def fresh_request_db():
            with Session(self.engine, autoflush=False, expire_on_commit=False) as reader:
                readers.append(reader)
                yield reader

        with self.http_client() as client, mock.patch.dict(main.app.dependency_overrides, {get_db: fresh_request_db}):
            headers = {"Authorization": "Bearer new"}
            first = client.get("/v1/stock-templates", headers=headers)
            self.assertEqual(first.status_code, 200, first.text)
            before = next(row for row in first.json()["items"] if row["template_id"] == str(template_id))
            self.assertEqual((before["name"], before["quantity_type"], before["is_recommended"]),
                             ("変更前の食品", "count", False))
            with Session(self.engine) as updater:
                changed = updater.get(ItemTemplate, template_id)
                changed.name, changed.quantity_type, changed.is_recommended = "変更後の食品", "bulk", True
                changed.sort_order = -100
                updater.commit()
            second = client.get("/v1/stock-templates", headers=headers)
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(second.json()["items"][0], {
                **before, "name": "変更後の食品", "quantity_type": "bulk", "is_recommended": True,
            })
        self.assertEqual(len(readers), 2)
        self.assertIsNot(readers[0], readers[1])


if __name__ == "__main__":
    unittest.main()
