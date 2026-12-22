"""Recipe search with real migrations and test-only data in disposable PostgreSQL.

Never set TEST_DATABASE_URL to a development/production database: other tests
in the full suite rebuild its tables. No recipe seed is installed here.
"""

from datetime import date
from decimal import Decimal
import os
from pathlib import Path
import unittest
from unittest import mock

from pydantic import ValidationError
from sqlalchemy import create_engine, delete, event, null, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from models import (Category, FoodTag, FoodTagGroup, Household, Recipe, RecipeAlternative, RecipeIngredient,
                    RecipeTag, StockItem, Subcategory, Unit)
from schemas.recipe_search import RecipeSearchCriteria
from services.recipe_id_validation import validate_recipe_ids
from services.recipe_search_service import RecipeSearchService


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class RecipeSearchDatabaseTests(unittest.TestCase):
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
        self.category = Category(code="search_major", name="検索テスト大分類")
        self.db.add(self.category)
        self.db.flush()
        self.minor = Subcategory(code="search_future_food", name="検索テスト小分類", category_id=self.category.id)
        self.other = Subcategory(code="search_other_food", name="別小分類", category_id=self.category.id)
        self.unit = self.db.scalar(select(Unit).order_by(Unit.id))
        self.db.add_all([self.minor, self.other])
        self.db.flush()
        self.service = RecipeSearchService(self.db)

    def recipe(self, code, **changes):
        values = dict(code=code, name=f"検索テスト{code}", servings=2, cook_minutes=60, steps=["手順1", "手順2"],
                      can_be_main_meal=True, cooking_method="非加熱", uses_fire=False, uses_microwave=False,
                      uses_cooking_water=False, cooking_water_ml=0, has_staple=True,
                      has_protein=False, has_vegetable=False)
        recipe = Recipe(**(values | changes))
        self.db.add(recipe)
        self.db.flush()
        return recipe

    def ingredient(self, recipe, **changes):
        values = dict(recipe_id=recipe.id, name="検索テスト材料", from_stock=True,
                      category_id=self.category.id, subcategory_id=self.minor.id,
                      amount=Decimal("1.25"), unit_id=self.unit.id)
        ingredient = RecipeIngredient(**(values | changes))
        self.db.add(ingredient)
        self.db.flush()
        return ingredient

    def search(self, mode="normal", codes=None):
        return self.service.search(RecipeSearchCriteria(
            stock_subcategory_codes=[self.minor.code] if codes is None else codes, mode=mode,
        ))

    def test_partial_match_returns_complete_recipe_and_all_ingredients(self):
        recipe = self.recipe("partial", uses_fire=True, uses_cooking_water=True,
                             cooking_water_ml=600, cooking_method="湯沸かし・茹でる・煮る")
        first = self.ingredient(recipe)
        self.ingredient(recipe, name="不足する別材料", subcategory_id=self.other.id, amount=Decimal("9999.99"))
        result = self.search()
        self.assertEqual(result.candidate_ids, [str(recipe.id)])
        data = result.recipes[0]
        self.assertEqual((data.id, data.code, data.servings, data.cook_minutes), (str(recipe.id), "partial", 2, 60))
        self.assertEqual(data.steps, ["手順1", "手順2"])
        self.assertEqual(data.cooking_water_ml, 600)  # stored for two portions, no scaling here
        self.assertEqual([i.name for i in data.ingredients], [first.name, "不足する別材料"])
        self.assertEqual(data.ingredients[0].category_major_code, self.category.code)
        self.assertEqual(data.ingredients[0].unit_code, self.unit.code)
        self.assertEqual(data.ingredients[1].amount, Decimal("9999.99"))
        self.assertEqual(data.tags, [])
        self.assertIsNone(data.note)

    def test_notes_and_tag_groups_for_candidates_and_alternatives_are_preserved(self):
        main_note = "  温めずに食べられる商品だけ\n商品の表示を確認  "
        primary = self.recipe("notes_primary", note=main_note)
        alternative = self.recipe("notes_alternative", note="代替の注意書き", can_be_main_meal=False)
        self.ingredient(primary)
        self.ingredient(alternative, subcategory_id=self.other.id, amount=None, unit_id=None)
        self.db.add(FoodTagGroup(code="search_new_group", name="追加グループ"))
        self.db.flush()
        self.db.add_all([
            FoodTag(code="search_grouped", name="食材", kind="ingredient", group_code="search_new_group"),
            FoodTag(code="search_ungrouped", name="未分類食材", kind="ingredient"),
            FoodTag(code="search_flavor", name="味付け", kind="flavor"),
            FoodTag(code="search_alt_grouped", name="代替食材", kind="ingredient", group_code="search_new_group"),
            FoodTag(code="search_other", name="その他", kind="other"),
        ])
        self.db.flush()
        self.db.add_all([
            RecipeTag(recipe_id=primary.id, tag_code=code)
            for code in ("search_grouped", "search_ungrouped", "search_flavor")
        ] + [RecipeTag(recipe_id=alternative.id, tag_code=code)
             for code in ("search_alt_grouped", "search_other")] + [
            RecipeAlternative(recipe_id=primary.id, alternative_recipe_id=alternative.id,
                              dislike_tag_code="search_grouped"),
        ])
        self.db.flush()
        result = self.search()
        self.assertEqual(result.candidate_ids, [str(primary.id)])
        main, alt = result.recipes
        self.assertEqual(main.note, main_note)
        self.assertEqual(alt.note, "代替の注意書き")
        self.assertEqual({tag.code: tag.group_code for tag in main.tags}, {
            "search_grouped": "search_new_group", "search_ungrouped": None, "search_flavor": None,
        })
        self.assertEqual({tag.code: tag.group_code for tag in alt.tags}, {
            "search_alt_grouped": "search_new_group", "search_other": None,
        })
        self.assertEqual(result.model_dump(mode="json")["recipes"][0]["note"], main_note)
        self.assertIsNone(alt.ingredients[0].amount)
        validate_recipe_ids([r.id for r in result.recipes], result.candidate_ids, [alt.id])
        with self.assertRaises(ValueError):
            validate_recipe_ids([r.id for r in result.recipes], [primary.code])

    def test_all_40_seeded_subcategories_are_searchable_without_fixed_codes_or_group_fallback(self):
        minors = self.db.scalars(select(Subcategory).where(
            Subcategory.id.not_in([self.minor.id, self.other.id]),
        ).order_by(Subcategory.id)).all()
        self.assertEqual(len(minors), 40)  # migration 0005 fixture, not a production search limit
        ids_by_code = {}
        for minor in minors:
            recipe = self.recipe(f"search_catalog_{minor.id}")
            self.ingredient(recipe, category_id=minor.category_id, subcategory_id=minor.id)
            ids_by_code[minor.code] = str(recipe.id)
        result = self.search(codes=list(ids_by_code))
        self.assertEqual(result.candidate_ids, list(ids_by_code.values()))
        new_codes = ["eggs", "tofu_and_natto", "dairy_products", "frozen_vegetables"]
        for code in new_codes:
            with self.subTest(code=code):
                single = self.search(codes=[code])
                self.assertEqual(single.candidate_ids, [ids_by_code[code]])
                self.assertEqual(single.recipes[0].ingredients[0].category_minor_code, code)
        # stockpile groups are not recipe-ingredient matching keys.
        self.assertEqual(self.search(codes=["main_dish"]).candidate_ids, [])

    def test_same_major_and_non_stock_materials_do_not_create_matches(self):
        other_recipe = self.recipe("same_major")
        self.ingredient(other_recipe, subcategory_id=self.other.id)
        pantry_only = self.recipe("pantry_only")
        self.ingredient(pantry_only, from_stock=False)
        self.assertEqual(self.search().candidate_ids, [])

    def test_modes_use_boolean_flags_and_main_meal_flag(self):
        expected = {"normal": [], "no_fire": [], "no_cooking_water": []}
        for code, flags in (
            ("cold", {}), ("fire", {"uses_fire": True}), ("microwave", {"uses_microwave": True}),
            ("water", {"uses_cooking_water": True, "cooking_water_ml": 200}),
            ("dessert", {"can_be_main_meal": False}),
        ):
            recipe = self.recipe(code, **flags)
            self.ingredient(recipe)
            if recipe.can_be_main_meal:
                expected["normal"].append(str(recipe.id))
                if not recipe.uses_fire and not recipe.uses_microwave:
                    expected["no_fire"].append(str(recipe.id))
                if not recipe.uses_cooking_water:
                    expected["no_cooking_water"].append(str(recipe.id))
        for mode in expected:
            with self.subTest(mode=mode):
                self.assertEqual(self.search(mode).candidate_ids, expected[mode])

    def test_cooking_time_limit_filters_main_and_alternative_recipes_at_boundary(self):
        primary = self.recipe('time_primary', cook_minutes=10)
        slow = self.recipe('time_slow', cook_minutes=11)
        alternative = self.recipe('time_alternative', cook_minutes=10, can_be_main_meal=False)
        slow_alternative = self.recipe('time_slow_alt', cook_minutes=11, can_be_main_meal=False)
        for recipe in (primary, slow):
            self.ingredient(recipe)
        self.db.add_all([RecipeAlternative(recipe_id=primary.id, alternative_recipe_id=r.id)
                         for r in (alternative, slow_alternative)])
        self.db.flush()
        for mode in ('normal', 'no_fire', 'no_cooking_water'):
            with self.subTest(mode=mode):
                result = self.service.search(RecipeSearchCriteria(
                    stock_subcategory_codes=[self.minor.code], mode=mode, cooking_time_minutes=10))
                self.assertEqual(result.candidate_ids, [str(primary.id)])
                self.assertEqual([r.id for r in result.recipes], [str(primary.id), str(alternative.id)])
                self.assertEqual([r.alternative_recipe_id for r in result.alternative_relations], [str(alternative.id)])
                self.assertTrue(all(r.cook_minutes <= 10 for r in result.recipes))
        # No caller limit retains the previous shared search behaviour.
        unlimited = self.search()
        self.assertEqual(unlimited.candidate_ids, [str(primary.id), str(slow.id)])
        self.assertIn(str(slow_alternative.id), [r.id for r in unlimited.recipes])

    def test_no_time_eligible_candidate_returns_empty_without_relaxing_conditions(self):
        self.ingredient(self.recipe('time_none', cook_minutes=11))
        for limit in (0, 10):
            with self.subTest(limit=limit):
                result = self.service.search(RecipeSearchCriteria(
                    stock_subcategory_codes=[self.minor.code], cooking_time_minutes=limit))
                self.assertEqual(result.model_dump(), dict(candidate_ids=[], recipes=[], alternative_relations=[]))
        instant = self.recipe('time_zero', cook_minutes=0)
        self.ingredient(instant)
        result = self.service.search(RecipeSearchCriteria(
            stock_subcategory_codes=[self.minor.code], cooking_time_minutes=0))
        self.assertEqual(result.candidate_ids, [str(instant.id)])

    def test_cooking_time_change_during_retrieval_fails_closed(self):
        def change(db, ids):
            db.get(Recipe, ids['recipe']).cook_minutes = 11
        with self.assertRaisesRegex(ValueError, 'changed during retrieval'):
            self.search_with_committed_change(change, cooking_time_minutes=10)

    def test_alternative_time_change_during_retrieval_is_not_exposed_to_agent(self):
        def change(db, ids):
            db.get(Recipe, ids['alternative']).cook_minutes = 11
        result, ids = self.search_with_committed_change(change, cooking_time_minutes=10)
        self.assertEqual(result.candidate_ids, [str(ids['recipe'])])
        self.assertEqual([r.id for r in result.recipes], [str(ids['recipe'])])
        self.assertEqual(result.alternative_relations, [])

    def test_null_amount_unit_and_pantry_classification_are_preserved(self):
        recipe = self.recipe("unknown")
        self.ingredient(recipe, amount=None, unit_id=None)
        self.ingredient(recipe, name="塩", from_stock=False, category_id=None, subcategory_id=None,
                        amount=None, unit_id=None)
        ingredients = self.search().recipes[0].ingredients
        self.assertIsNone(ingredients[0].amount)
        self.assertIsNone(ingredients[0].unit_code)
        self.assertEqual(ingredients[1].name, "塩")
        self.assertFalse(ingredients[1].from_stock)
        self.assertIsNone(ingredients[1].category_major_code)
        self.assertIsNone(ingredients[1].category_minor_code)
        self.assertIsNone(ingredients[1].amount)

    def test_direct_alternatives_include_full_details_without_deciding_eligibility(self):
        primary = self.recipe("primary")
        self.ingredient(primary)
        alternative = self.recipe("alternative", can_be_main_meal=False, uses_fire=True)
        self.ingredient(alternative, subcategory_id=self.other.id, amount=Decimal("0.01"))
        far = self.recipe("not_direct")
        self.db.add_all([
            FoodTag(code="search_curry", name="カレー", kind="flavor", sort_order=2),
            FoodTag(code="search_fish", name="魚", kind="ingredient", sort_order=1),
            FoodTag(code="search_dessert", name="デザート", kind="other", sort_order=3),
        ])
        self.db.flush()
        self.db.add_all([
            RecipeTag(recipe_id=primary.id, tag_code="search_curry"),
            RecipeTag(recipe_id=primary.id, tag_code="search_fish"),
            RecipeTag(recipe_id=alternative.id, tag_code="search_dessert"),
            RecipeAlternative(recipe_id=primary.id, alternative_recipe_id=alternative.id,
                              dislike_tag_code="search_curry"),
            RecipeAlternative(recipe_id=alternative.id, alternative_recipe_id=far.id),
        ])
        self.db.flush()
        result = self.search("no_fire")
        self.assertEqual(result.candidate_ids, [str(primary.id)])
        self.assertEqual([r.id for r in result.recipes], [str(primary.id), str(alternative.id)])
        self.assertEqual([(t.code, t.name, t.kind) for t in result.recipes[0].tags],
                         [("search_fish", "魚", "ingredient"), ("search_curry", "カレー", "flavor")])
        self.assertEqual(result.recipes[1].tags[0].kind, "other")
        self.assertEqual(result.recipes[1].ingredients[0].amount, Decimal("0.01"))
        self.assertEqual(result.alternative_relations[0].model_dump(), {
            "recipe_id": str(primary.id), "alternative_recipe_id": str(alternative.id),
            "dislike_tag_code": "search_curry",
        })
        validate_recipe_ids([r.id for r in result.recipes], result.candidate_ids, [str(alternative.id)])
        with self.assertRaises(ValueError):
            validate_recipe_ids([r.id for r in result.recipes], [str(far.id)])

    def test_invalid_registered_steps_raise_instead_of_being_replaced_or_hidden(self):
        # The DB checks JSON array shape, but not each element's type.
        recipe = self.recipe("invalid_steps", steps=[1])
        self.ingredient(recipe)
        with self.assertRaises(ValidationError):
            self.search()

    def test_overlapping_alternatives_cycles_and_duplicate_matches_do_not_duplicate_recipes(self):
        recipes = [self.recipe(code) for code in ("z", "a", "m", "b")]
        for recipe in recipes:
            self.ingredient(recipe)
            self.ingredient(recipe)  # same category may occupy two separate material lines
        self.db.add_all([
            RecipeAlternative(recipe_id=recipes[0].id, alternative_recipe_id=recipes[1].id),
            RecipeAlternative(recipe_id=recipes[1].id, alternative_recipe_id=recipes[0].id),
            RecipeAlternative(recipe_id=recipes[2].id, alternative_recipe_id=recipes[1].id),
        ])
        self.db.flush()
        result = self.search(codes=[self.minor.code, self.minor.code])
        ids = [str(recipe.id) for recipe in recipes]
        self.assertEqual(result.candidate_ids, ids)  # technical ID order, no top-3 limit/rank policy
        self.assertEqual([r.id for r in result.recipes], ids)
        self.assertEqual(len(result.alternative_relations), 3)
        self.assertTrue(all(relation.dislike_tag_code is None for relation in result.alternative_relations))
        self.assertTrue(all(len(r.ingredients) == 2 for r in result.recipes))

    def test_empty_and_unknown_codes_return_successful_empty_results(self):
        self.ingredient(self.recipe("unmatched"))
        for codes in ([], ["not_registered"]):
            with self.subTest(codes=codes):
                self.assertEqual(self.search(codes=codes).model_dump(), {
                    "candidate_ids": [], "recipes": [], "alternative_relations": [],
                })

    def test_only_selects_without_autoflush_or_household_queries(self):
        self.ingredient(self.recipe("read_only"))
        pending = Recipe(code="pending", name="未保存")  # deliberately incomplete; must not flush
        self.db.add(pending)
        statements = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            self.assertEqual(len(self.search().candidate_ids), 1)
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertTrue(statements)
        self.assertTrue(all(s.lstrip().upper().startswith("SELECT ") for s in statements))
        self.assertTrue(all("stock_items" not in s and "households" not in s and "users" not in s for s in statements))
        self.assertIn(pending, self.db.new)
        self.assertIsNone(pending.id)

    def test_household_inventory_is_not_read_or_changed(self):
        self.ingredient(self.recipe("shared"))
        before = self.search().model_dump()
        households = [Household(), Household()]
        self.db.add_all(households)
        self.db.flush()
        for i, household in enumerate(households):
            self.db.add(StockItem(household_id=household.id, name=f"検索外家庭在庫{i}",
                                  category_id=self.category.id, subcategory_id=self.minor.id,
                                  quantity_type="count", quantity=i + 1, unit_id=self.unit.id,
                                  expires_on=date(2027, 1, 1)))
        self.db.flush()
        self.assertEqual(self.search().model_dump(), before)
        quantities = self.db.scalars(select(StockItem.quantity).where(
            StockItem.household_id.in_([h.id for h in households]),
        ).order_by(StockItem.quantity)).all()
        self.assertEqual(quantities, [1, 2])

    def test_zero_and_empty_stocks_with_null_expiry_are_not_implicitly_used_or_changed(self):
        recipe = self.recipe("zero_stock_boundary")
        self.ingredient(recipe)
        household = Household()
        self.db.add(household)
        self.db.flush()
        stocks = [
            StockItem(household_id=household.id, name="数量0期限なし", category_id=self.category.id,
                      subcategory_id=self.minor.id, quantity_type="count", quantity=0, unit_id=self.unit.id,
                      expires_on=None, expiry_precision=null(), expiry_type=null()),
            StockItem(household_id=household.id, name="empty期限なし", category_id=self.category.id,
                      subcategory_id=self.minor.id, quantity_type="bulk", remaining_level="empty",
                      expires_on=None, expiry_precision=null(), expiry_type=null()),
        ]
        self.db.add_all(stocks)
        self.db.flush()
        for stock in stocks:
            self.db.refresh(stock)

        def snapshot():
            return [(s.id, s.quantity, s.remaining_level, s.expires_on, s.expiry_precision, s.expiry_type, s.version)
                    for s in stocks]

        before = snapshot()
        # The caller has no usable-stock codes: the service must not discover these rows itself.
        self.assertEqual(self.search(codes=[]).candidate_ids, [])
        # Codes alone carry no quantity/expiry. Invalid caller selection is not filtered here.
        self.assertEqual(self.search().candidate_ids, [str(recipe.id)])
        for stock in stocks:
            self.db.refresh(stock)
        self.assertEqual(snapshot(), before)
        self.assertTrue(all(s.expires_on is None and s.expiry_precision is None and s.expiry_type is None for s in stocks))

    def test_committed_recipe_change_is_visible_on_next_session(self):
        # Separate committed fixture, removed afterwards; never use a development DB here.
        with Session(self.engine) as writer:
            recipe = Recipe(code="search_committed", name="変更前", servings=1, cook_minutes=0, steps=[],
                            cooking_method="非加熱", uses_fire=False, uses_cooking_water=False,
                            has_staple=True, has_protein=False, has_vegetable=False)
            writer.add(recipe)
            writer.flush()
            minor_id = writer.scalar(select(Subcategory.id).order_by(Subcategory.id))
            code = writer.scalar(select(Subcategory.code).where(Subcategory.id == minor_id))
            writer.add(RecipeIngredient(recipe_id=recipe.id, name="材料", from_stock=True,
                                        subcategory_id=minor_id, amount=None))
            writer.commit()
            recipe_id = recipe.id
        try:
            criteria = RecipeSearchCriteria(stock_subcategory_codes=[code])
            with Session(self.engine) as reader:
                self.assertEqual(next(r for r in RecipeSearchService(reader).search(criteria).recipes
                                      if r.id == str(recipe_id)).name, "変更前")
            with Session(self.engine) as writer:
                writer.get(Recipe, recipe_id).name = "変更後"
                writer.commit()
            with Session(self.engine) as reader:
                self.assertEqual(next(r for r in RecipeSearchService(reader).search(criteria).recipes
                                      if r.id == str(recipe_id)).name, "変更後")
        finally:
            with Session(self.engine) as cleanup:
                cleanup.delete(cleanup.get(Recipe, recipe_id))
                cleanup.commit()

    def test_main_candidates_changed_between_sessions_are_rejected(self):
        changes = (
            ("fire", "no_fire", lambda db, ids: setattr(db.get(Recipe, ids["recipe"]), "uses_fire", True)),
            ("microwave", "no_fire", lambda db, ids: setattr(db.get(Recipe, ids["recipe"]), "uses_microwave", True)),
            ("water", "no_cooking_water",
             lambda db, ids: setattr(db.get(Recipe, ids["recipe"]), "uses_cooking_water", True)),
            ("main_meal", "normal", lambda db, ids: setattr(db.get(Recipe, ids["recipe"]), "can_be_main_meal", False)),
            ("subcategory", "normal", lambda db, ids: setattr(
                db.get(RecipeIngredient, ids["ingredient"]), "subcategory_id", ids["other_subcategory"],
            )),
            ("from_stock", "normal", lambda db, ids: setattr(
                db.get(RecipeIngredient, ids["ingredient"]), "from_stock", False,
            )),
            ("ingredient_deleted", "normal", lambda db, ids: db.delete(db.get(RecipeIngredient, ids["ingredient"]))),
        )
        for label, mode, change in changes:
            with self.subTest(change=label), self.assertRaisesRegex(ValueError, "changed during retrieval"):
                self.search_with_committed_change(change, mode=mode)

    def test_normal_mode_still_allows_equipment_changes_that_keep_candidates_eligible(self):
        def change(db, ids):
            recipe = db.get(Recipe, ids["recipe"])
            recipe.uses_fire, recipe.uses_microwave, recipe.uses_cooking_water = True, True, True

        result, ids = self.search_with_committed_change(change)
        self.assertEqual(result.candidate_ids, [str(ids["recipe"])])
        primary = next(r for r in result.recipes if r.id == str(ids["recipe"]))
        self.assertTrue(primary.uses_fire and primary.uses_microwave and primary.uses_cooking_water)
        validate_recipe_ids([r.id for r in result.recipes], result.candidate_ids, [str(ids["alternative"])])

    def test_partial_match_is_still_sufficient_after_one_material_changes(self):
        def change(db, ids):
            db.get(RecipeIngredient, ids["ingredient"]).subcategory_id = ids["other_subcategory"]

        result, ids = self.search_with_committed_change(change, second_match=True)
        self.assertEqual(result.candidate_ids, [str(ids["recipe"])])
        primary = next(r for r in result.recipes if r.id == str(ids["recipe"]))
        self.assertEqual(len(primary.ingredients), 2)
        self.assertEqual(sum(i.category_minor_code == ids["matching_code"] for i in primary.ingredients), 1)

    def test_alternatives_are_not_revalidated_under_main_candidate_conditions(self):
        def change(db, ids):
            alternative = db.get(Recipe, ids["alternative"])
            alternative.uses_fire, alternative.uses_microwave = True, True

        result, ids = self.search_with_committed_change(change, mode="no_fire")
        self.assertEqual(result.candidate_ids, [str(ids["recipe"])])
        alternative = next(r for r in result.recipes if r.id == str(ids["alternative"]))
        self.assertFalse(alternative.can_be_main_meal)
        self.assertTrue(alternative.uses_fire and alternative.uses_microwave)
        self.assertEqual(result.alternative_relations[0].alternative_recipe_id, alternative.id)

    def search_with_committed_change(self, change, *, mode="normal", second_match=False, cooking_time_minutes=None):
        """Deterministic interleaving: read candidate IDs, commit in another Session, read details.

        Only committed test fixtures in the disposable DB are used. Query results
        are not mocked; the event coordinates the two real database connections.
        """
        with Session(self.engine) as setup:
            minors = setup.scalars(select(Subcategory).order_by(Subcategory.id).limit(2)).all()
            values = dict(servings=1, cook_minutes=0, steps=[], cooking_method="非加熱", uses_fire=False,
                          uses_microwave=False, uses_cooking_water=False, has_staple=True,
                          has_protein=False, has_vegetable=False)
            primary = Recipe(code="search_race_main", name="競合テスト主候補", **values)
            alternative = Recipe(code="search_race_alt", name="競合テスト代替", can_be_main_meal=False, **values)
            setup.add_all([primary, alternative])
            setup.flush()
            ingredient = RecipeIngredient(recipe_id=primary.id, name="一致材料", from_stock=True,
                                          subcategory_id=minors[0].id, amount=None)
            setup.add(ingredient)
            if second_match:
                setup.add(RecipeIngredient(recipe_id=primary.id, name="もう1つの一致材料", from_stock=True,
                                           subcategory_id=minors[0].id, amount=None))
            setup.add(RecipeAlternative(recipe_id=primary.id, alternative_recipe_id=alternative.id))
            setup.flush()
            ids = dict(recipe=primary.id, alternative=alternative.id, ingredient=ingredient.id,
                       other_subcategory=minors[1].id, matching_code=minors[0].code)
            setup.commit()
        try:
            with Session(self.engine) as reader:
                connection = reader.connection()
                self.assertEqual(connection.get_isolation_level(), "READ COMMITTED")
                committed = []

                def commit_after_candidate_select(*_args):
                    with Session(self.engine) as writer:
                        change(writer, ids)
                        writer.commit()
                    committed.append(True)

                event.listen(connection, "after_cursor_execute", commit_after_candidate_select, once=True)
                result = RecipeSearchService(reader).search(RecipeSearchCriteria(
                    stock_subcategory_codes=[ids["matching_code"]], mode=mode, cooking_time_minutes=cooking_time_minutes,
                ))
                self.assertEqual(committed, [True])
                return result, ids
        finally:
            with Session(self.engine) as cleanup:
                cleanup.execute(delete(Recipe).where(Recipe.id.in_([ids["recipe"], ids["alternative"]])))
                cleanup.commit()
