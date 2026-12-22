"""Detail master reads using synthetic data on disposable PostgreSQL only.

The existing full migration suite rebuilds TEST_DATABASE_URL. Never use a
development DB here; this class otherwise rolls back its synthetic fixtures.
"""

from decimal import Decimal
import os
from pathlib import Path
import unittest
from unittest import mock
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import create_engine, delete, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from models import (Category, FoodTag, FoodTagGroup, Recipe, RecipeAlternative, RecipeIngredient,
                    RecipeTag, Subcategory, Unit)
from schemas.recipe_search import RecipeSearchCriteria
from services.recipe_detail_service import RecipeDetailService
from services.recipe_search_service import RecipeSearchService


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "Requires disposable TEST_DATABASE_URL")
class RecipeDetailDatabaseTests(unittest.TestCase):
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
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.service = RecipeDetailService(self.db)
        self.suffix = uuid4().hex[:12]
        self.category = self.db.scalar(select(Category).where(Category.code == "staple"))
        self.minor = self.db.scalar(select(Subcategory).where(Subcategory.code == "dried_noodles"))
        self.unit = self.db.scalar(select(Unit).where(Unit.code == "bag"))

    def recipe(self, label, **changes):
        values = dict(code=f"detail_{self.suffix}_{label}", name="  登録した料理  ", servings=2,
                      cook_minutes=15, steps=["  最初の手順  ", "次の手順\n注意"],
                      can_be_main_meal=True, cooking_method="湯沸かし・茹でる・煮る", uses_fire=True,
                      uses_microwave=True, uses_cooking_water=True, cooking_water_ml=601,
                      has_staple=True, has_protein=False, has_vegetable=True, note="  注意書き\n原材料を確認  ")
        recipe = Recipe(**(values | changes))
        self.db.add(recipe)
        self.db.flush()
        return recipe

    def ingredient(self, recipe, **changes):
        values = dict(recipe_id=recipe.id, name="登録材料", from_stock=True,
                      category_id=self.category.id, subcategory_id=self.minor.id,
                      amount=Decimal("0.01"), unit_id=self.unit.id)
        ingredient = RecipeIngredient(**(values | changes))
        self.db.add(ingredient)
        self.db.flush()
        return ingredient

    def test_master_fields_equipment_steps_and_registered_servings_water_are_unchanged(self):
        recipe = self.recipe("fields")
        detail = self.service.get(str(recipe.id))
        got = detail.recipe
        self.assertEqual((got.id, got.code, got.name, got.servings, got.cook_minutes),
                         (str(recipe.id), recipe.code, recipe.name, 2, 15))
        self.assertEqual(got.steps, recipe.steps)
        self.assertEqual((got.uses_fire, got.uses_microwave, got.uses_cooking_water, got.cooking_water_ml),
                         (True, True, True, 601))
        self.assertEqual((got.has_staple, got.has_protein, got.has_vegetable), (True, False, True))
        self.assertEqual((got.can_be_main_meal, got.cooking_method, got.note),
                         (True, recipe.cooking_method, recipe.note))
        self.assertEqual((got.ingredients, got.tags, detail.alternatives, detail.alternative_relations),
                         ([], [], (), ()))

    def test_materials_preserve_decimal_bounds_nulls_codes_and_order(self):
        recipe = self.recipe("ingredients")
        first = self.ingredient(recipe)
        second = self.ingredient(recipe, name="多い材料", amount=Decimal("9999.99"))
        third = self.ingredient(recipe, name="量不明の調味料", from_stock=False, category_id=None,
                                subcategory_id=None, amount=None, unit_id=None)
        got = self.service.get(str(recipe.id)).recipe.ingredients
        self.assertEqual([i.id for i in got], [str(i.id) for i in (first, second, third)])
        self.assertEqual((got[0].category_major_code, got[0].category_minor_code, got[0].unit_code),
                         (self.category.code, self.minor.code, self.unit.code))
        self.assertEqual([i.amount for i in got], [Decimal("0.01"), Decimal("9999.99"), None])
        self.assertIsInstance(got[0].amount, Decimal)
        self.assertFalse(got[2].from_stock)
        self.assertEqual((got[2].category_major_code, got[2].category_minor_code, got[2].unit_code),
                         (None, None, None))

    def test_tags_use_master_names_groups_null_and_stable_order(self):
        recipe = self.recipe("tags")
        group = FoodTagGroup(code=f"detail_{self.suffix}", name="テストグループ")
        self.db.add(group)
        self.db.flush()
        tags = [FoodTag(code=f"dt_{self.suffix}_{n}", name=f"タグ{n}", kind=kind,
                        group_code=group.code if n == 0 else None, sort_order=order)
                for n, (kind, order) in enumerate((("ingredient", 2), ("flavor", 1), ("other", 1)))]
        self.db.add_all(tags)
        self.db.flush()
        self.db.add_all([RecipeTag(recipe_id=recipe.id, tag_code=t.code) for t in reversed(tags)])
        self.db.flush()
        got = self.service.get(str(recipe.id)).recipe.tags
        expected = sorted(tags, key=lambda t: (t.sort_order, t.code))
        self.assertEqual([(t.code, t.name, t.kind, t.group_code) for t in got],
                         [(t.code, t.name, t.kind, t.group_code) for t in expected])

    def test_direct_alternatives_include_details_and_relations_without_recursing_or_filtering(self):
        root = self.recipe("root")
        first = self.recipe("alt1", can_be_main_meal=False, note=None)
        second = self.recipe("alt2", note="")
        indirect = self.recipe("indirect")
        self.ingredient(first, amount=None)
        self.db.add_all([RecipeAlternative(recipe_id=root.id, alternative_recipe_id=second.id),
                         RecipeAlternative(recipe_id=root.id, alternative_recipe_id=first.id),
                         RecipeAlternative(recipe_id=first.id, alternative_recipe_id=root.id),
                         RecipeAlternative(recipe_id=second.id, alternative_recipe_id=indirect.id)])
        self.db.flush()
        got = self.service.get(str(root.id))
        self.assertEqual([r.id for r in got.alternatives], [str(first.id), str(second.id)])
        self.assertEqual([(r.recipe_id, r.alternative_recipe_id, r.dislike_tag_code)
                          for r in got.alternative_relations],
                         [(str(root.id), str(first.id), None), (str(root.id), str(second.id), None)])
        self.assertIsNone(got.alternatives[0].note)
        self.assertIsNone(got.alternatives[0].ingredients[0].amount)
        self.assertEqual(got.alternatives[1].note, "")
        self.assertNotIn(str(indirect.id), [r.id for r in got.alternatives])

    def test_dislike_tag_code_in_alternative_relation_is_preserved(self):
        root, other = self.recipe("tagged_root"), self.recipe("tagged_alt")
        tag = FoodTag(code=f"dt_{self.suffix}", name="味付け", kind="flavor")
        self.db.add(tag)
        self.db.flush()
        self.db.add(RecipeAlternative(recipe_id=root.id, alternative_recipe_id=other.id, dislike_tag_code=tag.code))
        self.db.flush()
        self.assertEqual(self.service.get(str(root.id)).alternative_relations[0].dislike_tag_code, tag.code)

    def test_non_main_or_stock_unmatched_recipe_is_still_retrievable_by_id(self):
        recipe = self.recipe("not_candidate", can_be_main_meal=False)
        self.assertIsNotNone(self.service.get(str(recipe.id)))
        candidates = RecipeSearchService(self.db).search(RecipeSearchCriteria(stock_subcategory_codes=[self.minor.code]))
        self.assertNotIn(str(recipe.id), candidates.candidate_ids)

    def test_missing_and_deleted_recipe_are_none_without_code_lookup(self):
        recipe = self.recipe("deleted")
        recipe_id = str(recipe.id)
        self.db.execute(delete(Recipe).where(Recipe.id == recipe.id))
        self.assertIsNone(self.service.get(recipe_id))
        self.assertIsNone(self.service.get("9223372036854775807"))

    def test_zero_and_maximum_registered_values_are_not_scaled_or_capped(self):
        for label, values in (("zero", dict(cook_minutes=0, uses_fire=False, uses_microwave=False,
                                           uses_cooking_water=False, cooking_water_ml=0)),
                              ("max", dict(servings=32767, cook_minutes=32767, cooking_water_ml=2147483647))):
            recipe = self.recipe(label, **values)
            got = self.service.get(str(recipe.id)).recipe
            self.assertEqual((got.servings, got.cook_minutes, got.cooking_water_ml),
                             (recipe.servings, recipe.cook_minutes, recipe.cooking_water_ml))

    def test_read_only_no_household_data_autoflush_transaction_control_or_pending_overwrite(self):
        recipe = self.recipe("read_only")
        original_name = recipe.name
        recipe.name = "未flushの編集"
        pending = RecipeIngredient(recipe_id=recipe.id, name="未保存の調味料", from_stock=False)
        self.db.add(pending)
        statements = []
        def capture(_conn, _cursor, statement, *_args):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            with mock.patch.object(self.db, "commit") as commit, mock.patch.object(self.db, "rollback") as rollback:
                detail = self.service.get(str(recipe.id))
                commit.assert_not_called()
                rollback.assert_not_called()
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertEqual(detail.recipe.name, original_name)
        self.assertEqual(recipe.name, "未flushの編集")
        self.assertIn(recipe, self.db.dirty)
        self.assertIn(pending, self.db.new)
        self.assertEqual(detail.recipe.ingredients, [])
        self.assertTrue(statements)
        for statement in statements:
            self.assertTrue(statement.lstrip().startswith("SELECT "))
            for forbidden in ("households", "family_members", "stock_items", "meal_plans", "cook_logs"):
                self.assertNotIn(forbidden, statement)
        self.assertTrue(self.db.in_transaction())

    def test_real_db_failure_is_propagated_not_a_normal_missing_recipe(self):
        def fail(_conn, _cursor, statement, *_args):
            if "FROM recipes" in statement:
                raise OperationalError("synthetic", {}, Exception("test-only failure"))
        event.listen(self.engine, "before_cursor_execute", fail)
        try:
            with self.assertRaises(OperationalError):
                self.service.get("1")
        finally:
            event.remove(self.engine, "before_cursor_execute", fail)

    def test_corrupt_db_step_element_is_rejected_instead_of_coerced(self):
        recipe = self.recipe("invalid_steps")
        self.db.execute(text("UPDATE recipes SET steps = '[1]'::jsonb WHERE id = :id"), {"id": recipe.id})
        with self.assertRaises(ValidationError):
            self.service.get(str(recipe.id))

    def test_next_lookup_reflects_note_and_direct_alternative_changes_without_cache(self):
        root, alternative = self.recipe("refresh_root"), self.recipe("refresh_alt")
        self.db.add(RecipeAlternative(recipe_id=root.id, alternative_recipe_id=alternative.id))
        self.db.flush()
        before = self.service.get(str(root.id))
        root.note = None
        self.db.execute(delete(RecipeAlternative).where(RecipeAlternative.recipe_id == root.id))
        self.db.flush()
        after = self.service.get(str(root.id))
        self.assertEqual(before.recipe.note, "  注意書き\n原材料を確認  ")
        self.assertIsNone(after.recipe.note)
        self.assertEqual((len(before.alternatives), after.alternatives, after.alternative_relations), (1, (), ()))


if __name__ == "__main__":
    unittest.main()
