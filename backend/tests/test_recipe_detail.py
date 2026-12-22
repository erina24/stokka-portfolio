"""Master detail internal boundary; does not establish a public HTTP schema."""

from contextlib import nullcontext
import unittest
from unittest.mock import Mock

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from services.recipe_detail_service import RecipeDetailService


class RecipeDetailBoundaryTests(unittest.TestCase):
    def db(self):
        db = Mock()
        db.no_autoflush = nullcontext()
        return db

    def test_invalid_ids_are_rejected_before_sql_without_coercion_or_code_fallback(self):
        for recipe_id in (None, True, 1, 1.0, "", "0", "-1", "01", "１", " 1", "1 ", "1\n",
                          "R001", "1.0", "1 OR 1=1", "9223372036854775808", "9" * 5000):
            with self.subTest(recipe_id=repr(recipe_id)[:40]):
                db = self.db()
                with self.assertRaises(ValidationError):
                    RecipeDetailService(db).get(recipe_id)
                db.scalar.assert_not_called()
                db.execute.assert_not_called()
                db.commit.assert_not_called()

    def test_missing_positive_id_returns_none_not_an_empty_or_generated_recipe(self):
        for recipe_id in ("1", "9007199254740993", "9223372036854775807"):
            with self.subTest(recipe_id=recipe_id):
                db = self.db()
                db.scalar.return_value = None
                self.assertIsNone(RecipeDetailService(db).get(recipe_id))
                statement = db.scalar.call_args.args[0]
                self.assertIn(int(recipe_id), statement.compile().params.values())
                db.execute.assert_not_called()
                db.commit.assert_not_called()
                db.rollback.assert_not_called()
                db.flush.assert_not_called()

    def test_database_failure_is_not_converted_to_missing_recipe(self):
        db = self.db()
        error = OperationalError("SELECT", {}, Exception("synthetic failure"))
        db.scalar.side_effect = error
        with self.assertRaises(OperationalError) as caught:
            RecipeDetailService(db).get("1")
        self.assertIs(caught.exception, error)
        db.rollback.assert_not_called()
        db.commit.assert_not_called()

    def test_failure_after_id_lookup_does_not_return_partial_detail(self):
        db = self.db()
        db.scalar.return_value = 1
        error = OperationalError("SELECT", {}, Exception("synthetic failure"))
        db.execute.side_effect = error
        with self.assertRaises(OperationalError) as caught:
            RecipeDetailService(db).get("1")
        self.assertIs(caught.exception, error)
        db.commit.assert_not_called()

    def test_main_or_alternative_disappearance_is_not_silently_dropped(self):
        for relations, remaining in (
            ([], []),
            ([Mock(recipe_id=1, alternative_recipe_id=2, dislike_tag_code=None)], [{"id": 1}]),
        ):
            with self.subTest(remaining=remaining):
                db = self.db()
                db.scalar.return_value = 1
                details = Mock()
                details.mappings.return_value.all.return_value = remaining
                db.execute.side_effect = [relations, details]
                with self.assertRaisesRegex(ValueError, "changed during retrieval"):
                    RecipeDetailService(db).get("1")
                db.commit.assert_not_called()
                db.rollback.assert_not_called()
                db.flush.assert_not_called()


if __name__ == "__main__":
    unittest.main()
