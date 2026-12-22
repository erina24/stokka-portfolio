"""Stripe の値段の ID を、環境変数から plans に入れる(seed_prices.py・#40)

テストの price ID は、形だけまねた意味のない文字です。DB のテストは TEST_DATABASE_URL があるときだけ動く。
"""

import os
import unittest
from unittest import mock

from seed_prices import read_price_ids, update_price_ids

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
LIGHT = "price_" + "dummyLight1"
FAMILY = "price_" + "dummyFamily1"


class ReadPriceIdsTests(unittest.TestCase):
    def test_reads_and_skips_empty(self):
        self.assertEqual(read_price_ids({"STRIPE_PRICE_ID_LIGHT": f" {LIGHT} "}), {"light": LIGHT})
        self.assertEqual(read_price_ids({"STRIPE_PRICE_ID_LIGHT": "", "STRIPE_PRICE_ID_FAMILY": " "}), {})
        both = {"STRIPE_PRICE_ID_LIGHT": LIGHT, "STRIPE_PRICE_ID_FAMILY": FAMILY}
        self.assertEqual(read_price_ids(both), {"light": LIGHT, "family": FAMILY})

    def test_bad_values_stop_without_showing_value(self):
        for value in ("prod_123", "price_", "price_abc def", "sk_test_secret"):
            with self.subTest(value=value), self.assertRaises(ValueError) as caught:
                read_price_ids({"STRIPE_PRICE_ID_LIGHT": value})
            self.assertNotIn(value, str(caught.exception))

    def test_same_id_for_two_plans_is_rejected(self):
        with self.assertRaises(ValueError):
            read_price_ids({"STRIPE_PRICE_ID_LIGHT": LIGHT, "STRIPE_PRICE_ID_FAMILY": LIGHT})


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class UpdatePriceIdsDbTests(unittest.TestCase):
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

        from models import Plan

        with Session(self.engine) as db:
            self.original = {code: db.get(Plan, code).stripe_price_id for code in ("light", "family")}

    def tearDown(self):
        from sqlalchemy.orm import Session

        from models import Plan

        with Session(self.engine) as db, db.begin():
            for code, value in self.original.items():
                db.get(Plan, code).stripe_price_id = value

    def prices(self):
        from sqlalchemy.orm import Session

        from models import Plan

        with Session(self.engine) as db:
            return {code: db.get(Plan, code).stripe_price_id for code in ("free", "light", "family")}

    def test_update_is_repeatable_and_leaves_others(self):
        from sqlalchemy.orm import Session

        for _ in range(2):  # 2回動かしても同じ
            with Session(self.engine) as db, db.begin():
                self.assertEqual(update_price_ids(db, {"light": LIGHT}), 1)
        prices = self.prices()
        self.assertEqual(prices["light"], LIGHT)
        self.assertIsNone(prices["free"])
        self.assertEqual(prices["family"], self.original["family"])


if __name__ == "__main__":
    unittest.main()
