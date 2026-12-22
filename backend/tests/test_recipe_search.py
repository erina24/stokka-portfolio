"""DB recipe search internal contracts; no Agent/public HTTP contract is defined here."""

from contextlib import nullcontext
from decimal import Decimal
import unittest
from unittest.mock import Mock

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from schemas.recipe_search import (
    RecipeSearchCriteria, RecipeSearchIngredient, RecipeSearchRecipe, RecipeSearchResult, RecipeSearchTag,
)
from services.recipe_search_service import RecipeSearchService


class RecipeSearchContractTests(unittest.TestCase):
    def test_modes_and_unlisted_master_codes_are_accepted(self):
        for mode in ("normal", "no_fire", "no_cooking_water"):
            with self.subTest(mode=mode):
                criteria = RecipeSearchCriteria(stock_subcategory_codes=["future_food"], mode=mode)
                self.assertEqual(criteria.stock_subcategory_codes, ["future_food"])
                self.assertEqual(criteria.mode, mode)

    def test_default_mode_and_duplicate_codes(self):
        criteria = RecipeSearchCriteria(stock_subcategory_codes=["rice", "rice"])
        self.assertEqual(criteria.mode, "normal")
        self.assertEqual(criteria.stock_subcategory_codes, ["rice", "rice"])

    def test_cooking_time_limit_is_optional_and_preserves_integer_boundary(self):
        self.assertIsNone(RecipeSearchCriteria(stock_subcategory_codes=[]).cooking_time_minutes)
        for minutes in (None, 0, 10, 20, 30):
            with self.subTest(minutes=minutes):
                criteria = RecipeSearchCriteria(stock_subcategory_codes=[], cooking_time_minutes=minutes)
                self.assertEqual(criteria.cooking_time_minutes, minutes)

    def test_cooking_time_limit_rejects_invalid_values_without_coercion(self):
        for minutes in (-1, True, False, '10', 10.0, [], {}):
            with self.subTest(minutes=minutes), self.assertRaises(ValidationError):
                RecipeSearchCriteria(stock_subcategory_codes=[], cooking_time_minutes=minutes)

    def test_empty_codes_are_valid_and_mean_no_matching_inventory(self):
        self.assertEqual(RecipeSearchCriteria(stock_subcategory_codes=[]).stock_subcategory_codes, [])

    def test_codes_are_required(self):
        with self.assertRaises(ValidationError):
            RecipeSearchCriteria()

    def test_invalid_code_collections_and_items_are_not_coerced(self):
        for value in (None, "rice", ("rice",), {"rice"}, [1], [True], [None], [""], [" \t"], ["x" * 31]):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                RecipeSearchCriteria(stock_subcategory_codes=value)

    def test_invalid_modes_and_unagreed_conditions_are_rejected(self):
        for values in ({"mode": None}, {"mode": "other"}, {"mode": 1}, {"limit": 3},
                       {"household_id": "1"}, {"max_cook_minutes": 30}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                RecipeSearchCriteria(stock_subcategory_codes=[], **values)

    def test_ingredient_preserves_unknown_amount_and_unit(self):
        ingredient = self.ingredient(amount=None, unit_code=None)
        self.assertIsNone(ingredient.amount)
        self.assertIsNone(ingredient.unit_code)

    def test_ingredient_preserves_decimal_without_float_or_scaling(self):
        self.assertEqual(self.ingredient().amount, Decimal("0.01"))
        self.assertIsInstance(self.ingredient().amount, Decimal)

    def test_non_stock_ingredient_preserves_null_classification(self):
        ingredient = self.ingredient(from_stock=False, category_major_code=None, category_minor_code=None,
                                     amount=None, unit_code=None)
        self.assertEqual(ingredient.name, "材料")
        self.assertIsNone(ingredient.category_minor_code)

    def test_stock_ingredient_requires_subcategory(self):
        with self.assertRaises(ValidationError):
            self.ingredient(category_minor_code=None)

    def test_internal_ids_are_positive_bigint_strings(self):
        self.assertEqual(self.ingredient(id="9223372036854775807").id, "9223372036854775807")
        for value in (1, True, "R001", "0", "-1", "", "9223372036854775808"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.ingredient(id=value)

    def test_empty_result_is_distinct_from_database_failure(self):
        result = RecipeSearchResult(candidate_ids=[], recipes=[], alternative_relations=[])
        self.assertEqual(result.model_dump(), {"candidate_ids": [], "recipes": [], "alternative_relations": []})

    def test_note_text_and_null_are_preserved_in_serializable_data(self):
        for note in (None, "", "  商品の表示を確認\n温めずに食べられる商品だけ  "):
            with self.subTest(note=note):
                recipe = self.recipe(note=note)
                self.assertEqual(recipe.note, note)
                self.assertEqual(recipe.model_dump(mode="json")["note"], note)

    def test_note_rejects_non_text_values_without_coercion(self):
        for note in (0, True, [], {}):
            with self.subTest(note=note), self.assertRaises(ValidationError):
                self.recipe(note=note)

    def test_tag_group_code_is_nullable_and_not_a_fixed_enum(self):
        for kind, group_code in (("ingredient", "future_group"), ("ingredient", None),
                                 ("flavor", None), ("other", None)):
            with self.subTest(kind=kind, group_code=group_code):
                tag = RecipeSearchTag(code="test", name="タグ", kind=kind, group_code=group_code)
                self.assertEqual(tag.model_dump(mode="json")["group_code"], group_code)

    def test_nullable_note_and_group_code_are_required_and_invalid_group_types_are_rejected(self):
        recipe = self.recipe().model_dump()
        recipe.pop("note")
        with self.assertRaises(ValidationError):
            RecipeSearchRecipe.model_validate(recipe)
        for changes in ({}, {"group_code": 1}, {"group_code": True}, {"group_code": []}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                RecipeSearchTag(code="test", name="タグ", kind="ingredient", **changes)

    def test_database_failure_propagates_even_with_empty_codes(self):
        for codes in (["rice"], []):
            db = Mock()
            db.no_autoflush = nullcontext()
            error = OperationalError("SELECT", {}, Exception("test-only failure"))
            db.scalars.side_effect = error
            with self.subTest(codes=codes), self.assertRaises(OperationalError) as caught:
                RecipeSearchService(db).search(RecipeSearchCriteria(stock_subcategory_codes=codes))
            self.assertIs(caught.exception, error)
            db.commit.assert_not_called()
            db.rollback.assert_not_called()
            db.flush.assert_not_called()

    def test_failure_after_candidate_lookup_does_not_return_partial_candidates(self):
        db = Mock()
        db.no_autoflush = nullcontext()
        db.scalars.return_value = [1]
        db.execute.side_effect = OperationalError("SELECT", {}, Exception("test-only failure"))
        with self.assertRaises(OperationalError):
            RecipeSearchService(db).search(RecipeSearchCriteria(stock_subcategory_codes=["rice"]))
        db.commit.assert_not_called()

    def test_recipe_disappearing_during_retrieval_raises_without_returning_partial_results(self):
        cases = (
            ("only_candidate_deleted", [1], [], []),
            ("one_candidate_deleted", [1, 2], [], [{"id": 1}]),
            ("alternative_deleted", [1],
             [Mock(recipe_id=1, alternative_recipe_id=2, dislike_tag_code=None)], [{"id": 1}]),
        )
        for label, candidate_ids, relations, remaining_rows in cases:
            with self.subTest(case=label):
                db = Mock()
                db.no_autoflush = nullcontext()
                db.scalars.return_value = candidate_ids
                details = Mock()
                details.mappings.return_value.all.return_value = remaining_rows
                db.execute.side_effect = [relations, details]

                with self.assertRaisesRegex(ValueError, "changed during retrieval"):
                    RecipeSearchService(db).search(RecipeSearchCriteria(stock_subcategory_codes=["rice"]))

                self.assertEqual(db.execute.call_count, 2)
                db.commit.assert_not_called()
                db.rollback.assert_not_called()
                db.flush.assert_not_called()

    @staticmethod
    def ingredient(**changes):
        values = dict(id="1", name="材料", from_stock=True, category_major_code="staple",
                      category_minor_code="rice", amount=Decimal("0.01"), unit_code="g")
        return RecipeSearchIngredient(**(values | changes))

    @staticmethod
    def recipe(**changes):
        values = dict(id="1", code="R017", name="レシピ", servings=2, cook_minutes=10, steps=["手順"],
                      can_be_main_meal=True, cooking_method="非加熱", uses_fire=False, uses_microwave=False,
                      uses_cooking_water=False, cooking_water_ml=0, has_staple=True,
                      has_protein=False, has_vegetable=False, ingredients=[], tags=[], note=None)
        return RecipeSearchRecipe(**(values | changes))
