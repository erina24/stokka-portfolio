"""レシピまわりの表のマイグレーションと制約のテスト(DB設計 4-11・4-12・4-12a・4-12b・4-12c)。

test_db_stock_items.py と同じく、TEST_DATABASE_URL にテスト専用の DB を入れたときだけ動く。
"""

import os
import unittest
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

RECIPE_TABLES = {"food_tags", "recipes", "recipe_ingredients", "recipe_tags", "recipe_alternatives"}


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class RecipesMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # database.py は import したときに DATABASE_URL を読むので、先に入れかえる
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine

        from database import get_database_url

        cls.command = command
        cls.config = Config(str(BACKEND_DIR / "alembic.ini"))
        command.downgrade(cls.config, "base")
        command.upgrade(cls.config, "head")
        cls.engine = create_engine(get_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from models import FoodTag

        self.session = Session(self.engine)
        # タグの中身はひとみさんが用意する(#33)。テストでは仮のタグを使う(tearDown の rollback で消える)
        self.session.add_all(
            [
                FoodTag(code="test_curry", name="カレー", kind="ingredient"),
                FoodTag(code="test_spicy", name="からい", kind="flavor"),
            ]
        )
        self.session.flush()

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    # --- 手伝い ---

    def master_id(self, model, code):
        from sqlalchemy import select

        return self.session.scalar(select(model.id).where(model.code == code))

    def recipe(self, **overrides):
        """さば缶のカレー(2人分)。overrides で項目を変える。"""
        from models import Recipe

        values = {
            "code": "test_saba_curry",
            "name": "さば缶カレー",
            "servings": 2,
            "cook_minutes": 15,
            "steps": ["お湯をわかす", "さば缶とルゥを入れる"],
            "cooking_method": "湯沸かし・茹でる・煮る",
            "uses_fire": True,
            "uses_cooking_water": True,
            "cooking_water_ml": 400,
            "has_staple": False,
            "has_protein": True,
            "has_vegetable": False,
        }
        values.update(overrides)
        return Recipe(**values)

    def saved_recipe(self, **overrides):
        recipe = self.recipe(**overrides)
        self.session.add(recipe)
        self.session.flush()
        return recipe

    def assert_rejected(self, obj):
        """保存できないことを確かめる。セーブポイントで戻すので、前に入れた行は残る。"""
        from sqlalchemy.exc import IntegrityError

        savepoint = self.session.begin_nested()
        self.session.add(obj)
        with self.assertRaises(IntegrityError):
            self.session.flush()
        savepoint.rollback()

    # --- recipes ---

    def test_recipe_defaults(self):
        recipe = self.saved_recipe(cooking_water_ml=0, uses_cooking_water=False)
        self.session.refresh(recipe)
        self.assertIsNotNone(recipe.id)
        self.assertTrue(recipe.can_be_main_meal)
        self.assertFalse(recipe.uses_microwave)
        self.assertIsNone(recipe.meal_slots)
        self.assertEqual(recipe.steps, ["お湯をわかす", "さば缶とルゥを入れる"])
        self.assertIsNotNone(recipe.created_at)

    def test_cooking_water_ml_defaults_to_zero(self):
        from sqlalchemy import text

        self.session.execute(
            text(
                "INSERT INTO recipes (code, name, servings, cook_minutes, steps, cooking_method, uses_fire, "
                "uses_cooking_water, has_staple, has_protein, has_vegetable) VALUES ('test_no_water', 'ツナのせ', 1, "
                "5, '[\"のせる\"]', '非加熱', false, false, false, true, false)"
            )
        )
        water = self.session.scalar(text("SELECT cooking_water_ml FROM recipes WHERE code = 'test_no_water'"))
        self.assertEqual(water, 0)

    def test_recipe_code_is_unique(self):
        self.saved_recipe()
        self.assert_rejected(self.recipe(name="べつの名前"))

    def test_cooking_method_values(self):
        for method in ("非加熱", "湯せん", "湯沸かし・茹でる・煮る", "炒める"):
            self.saved_recipe(code=f"test_{method}", cooking_method=method)
        self.assert_rejected(self.recipe(code="test_bad_method", cooking_method="焼く"))

    def test_number_rules(self):
        self.assert_rejected(self.recipe(servings=0))
        self.assert_rejected(self.recipe(cook_minutes=-1))
        self.assert_rejected(self.recipe(cooking_water_ml=-1))

    def test_no_cooking_water_means_zero_ml(self):
        # 調理の水を使わないのに水の量がある → 3日分の水の計算がずれるのでことわる
        self.assert_rejected(self.recipe(uses_cooking_water=False, cooking_water_ml=200))
        self.saved_recipe(uses_cooking_water=False, cooking_water_ml=0)

    def test_steps_must_be_array(self):
        self.assert_rejected(self.recipe(steps={"1": "お湯をわかす"}))
        self.assert_rejected(self.recipe(steps="お湯をわかす"))

    # --- recipe_ingredients ---

    def ingredient(self, recipe, **overrides):
        from models import Category, RecipeIngredient, Subcategory, Unit

        values = {
            "recipe_id": recipe.id,
            "name": "さば缶",
            "from_stock": True,
            "category_id": self.master_id(Category, "fish"),
            "subcategory_id": self.master_id(Subcategory, "canned_fish_in_water"),
            "amount": Decimal("1"),
            "unit_id": self.master_id(Unit, "can"),
        }
        values.update(overrides)
        return RecipeIngredient(**values)

    def test_ingredients_are_saved_in_order(self):
        recipe = self.saved_recipe()
        self.session.add_all(
            [
                self.ingredient(recipe),
                self.ingredient(
                    recipe, name="にんじん", from_stock=False, category_id=None, subcategory_id=None,
                    amount=None, unit_id=None,
                ),
            ]
        )
        self.session.flush()
        self.session.expire(recipe)
        self.assertEqual([i.name for i in recipe.ingredients], ["さば缶", "にんじん"])
        self.assertEqual(recipe.ingredients[0].amount, Decimal("1.00"))

    def test_from_stock_needs_subcategory(self):
        # 在庫と合わせるのは小分類だけ。在庫から使う材料に小分類がないのはことわる
        recipe = self.saved_recipe()
        self.assert_rejected(self.ingredient(recipe, subcategory_id=None))

    def test_amount_must_be_positive(self):
        recipe = self.saved_recipe()
        self.assert_rejected(self.ingredient(recipe, amount=Decimal("0")))

    def test_unknown_master_is_rejected(self):
        recipe = self.saved_recipe()
        self.assert_rejected(self.ingredient(recipe, subcategory_id=999999))

    def test_subcategory_in_use_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        recipe = self.saved_recipe()
        self.session.add(self.ingredient(recipe))
        self.session.flush()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM subcategories WHERE code = 'canned_fish_in_water'"))

    # --- food_tags・recipe_tags ---

    def test_food_tag_kind(self):
        from models import FoodTag

        self.session.add(FoodTag(code="test_dessert", name="デザート", kind="other"))
        self.session.flush()
        self.assert_rejected(FoodTag(code="test_bad", name="へん", kind="allergy"))

    def test_recipe_tags(self):
        from models import RecipeTag

        recipe = self.saved_recipe()
        self.session.add_all(
            [RecipeTag(recipe_id=recipe.id, tag_code="test_curry"), RecipeTag(recipe_id=recipe.id, tag_code="test_spicy")]
        )
        self.session.flush()
        self.session.expire(recipe)
        self.assertEqual({t.tag_code for t in recipe.tags}, {"test_curry", "test_spicy"})

    def test_recipe_tag_rules(self):
        from models import RecipeTag

        recipe = self.saved_recipe()
        # food_tags にないタグはことわる
        self.assert_rejected(RecipeTag(recipe_id=recipe.id, tag_code="no_such_tag"))
        # 同じタグは2回付けられない(主キー)
        self.session.add(RecipeTag(recipe_id=recipe.id, tag_code="test_curry"))
        self.session.flush()
        self.session.expunge_all()
        self.assert_rejected(RecipeTag(recipe_id=recipe.id, tag_code="test_curry"))

    def test_tag_in_use_cannot_be_deleted(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        from models import RecipeTag

        recipe = self.saved_recipe()
        self.session.add(RecipeTag(recipe_id=recipe.id, tag_code="test_curry"))
        self.session.flush()
        with self.assertRaises(IntegrityError):
            self.session.execute(text("DELETE FROM food_tags WHERE code = 'test_curry'"))

    # --- recipe_alternatives ---

    def test_alternatives(self):
        from models import RecipeAlternative

        curry = self.saved_recipe()
        wakame = self.saved_recipe(code="test_wakame_tuna", name="わかめ飯とツナ")
        self.session.add(
            RecipeAlternative(recipe_id=curry.id, alternative_recipe_id=wakame.id, dislike_tag_code="test_curry")
        )
        self.session.flush()
        self.session.expire(curry)
        self.assertEqual([a.alternative_recipe.name for a in curry.alternatives], ["わかめ飯とツナ"])
        self.assertEqual(curry.alternatives[0].dislike_tag_code, "test_curry")

    def test_alternative_rules(self):
        from models import RecipeAlternative

        curry = self.saved_recipe()
        # 自分自身を代わりにしない
        self.assert_rejected(RecipeAlternative(recipe_id=curry.id, alternative_recipe_id=curry.id))
        wakame = self.saved_recipe(code="test_wakame_tuna", name="わかめ飯とツナ")
        # food_tags にないタグはことわる
        self.assert_rejected(
            RecipeAlternative(recipe_id=curry.id, alternative_recipe_id=wakame.id, dislike_tag_code="no_such_tag")
        )

    # --- 消したとき ---

    def test_deleting_recipe_deletes_children(self):
        from sqlalchemy import text

        from models import RecipeAlternative, RecipeTag

        curry = self.saved_recipe()
        wakame = self.saved_recipe(code="test_wakame_tuna", name="わかめ飯とツナ")
        self.session.add_all(
            [
                self.ingredient(curry),
                RecipeTag(recipe_id=curry.id, tag_code="test_curry"),
                RecipeAlternative(recipe_id=curry.id, alternative_recipe_id=wakame.id),
            ]
        )
        self.session.flush()
        curry_id, wakame_id = curry.id, wakame.id
        self.session.expunge_all()
        self.session.execute(text("DELETE FROM recipes WHERE id = :id"), {"id": curry_id})
        for table in ("recipe_ingredients", "recipe_tags", "recipe_alternatives"):
            count = self.session.scalar(text(f"SELECT count(*) FROM {table} WHERE recipe_id = :id"), {"id": curry_id})
            self.assertEqual(count, 0, table)
        # 代わりのレシピのほうは残る
        self.assertEqual(self.session.scalar(text("SELECT count(*) FROM recipes WHERE id = :id"), {"id": wakame_id}), 1)

    def test_deleting_alternative_recipe_deletes_link(self):
        from sqlalchemy import text

        from models import RecipeAlternative

        curry = self.saved_recipe()
        wakame = self.saved_recipe(code="test_wakame_tuna", name="わかめ飯とツナ")
        self.session.add(RecipeAlternative(recipe_id=curry.id, alternative_recipe_id=wakame.id))
        self.session.flush()
        curry_id, wakame_id = curry.id, wakame.id
        self.session.expunge_all()
        self.session.execute(text("DELETE FROM recipes WHERE id = :id"), {"id": wakame_id})
        count = self.session.scalar(
            text("SELECT count(*) FROM recipe_alternatives WHERE recipe_id = :id"), {"id": curry_id}
        )
        self.assertEqual(count, 0)

    def test_session_delete_recipe_with_children(self):
        # ORM で消しても、子の行は DB の CASCADE で消える(NULL にしようとしない)
        from sqlalchemy import text

        from models import RecipeTag

        recipe = self.saved_recipe()
        self.session.add_all([self.ingredient(recipe), RecipeTag(recipe_id=recipe.id, tag_code="test_curry")])
        self.session.flush()
        recipe_id = recipe.id
        self.session.expire(recipe)
        _ = recipe.ingredients, recipe.tags
        self.session.delete(recipe)
        self.session.flush()
        count = self.session.scalar(
            text("SELECT count(*) FROM recipe_ingredients WHERE recipe_id = :id"), {"id": recipe_id}
        )
        self.assertEqual(count, 0)

    # --- インデックス(DB設計 5章:外部キーの列にはインデックス) ---

    def test_foreign_key_indexes(self):
        from sqlalchemy import inspect

        inspector = inspect(self.engine)

        def indexed_columns(table):
            return {tuple(ix["column_names"]) for ix in inspector.get_indexes(table)}

        self.assertTrue(
            {("recipe_id",), ("category_id",), ("subcategory_id",), ("unit_id",)}
            <= indexed_columns("recipe_ingredients")
        )
        self.assertIn(("tag_code",), indexed_columns("recipe_tags"))
        self.assertTrue(
            {("alternative_recipe_id",), ("dislike_tag_code",)} <= indexed_columns("recipe_alternatives")
        )

    # --- マイグレーションの行き来 ---

    def test_downgrade_to_0003_and_upgrade_again(self):
        from sqlalchemy import inspect

        self.session.rollback()
        self.session.close()
        try:
            self.command.downgrade(self.config, "0003")
            names = set(inspect(self.engine).get_table_names())
            self.assertFalse(RECIPE_TABLES & names)
            self.assertIn("stock_items", names)
        finally:
            self.command.upgrade(self.config, "head")
        names = set(inspect(self.engine).get_table_names())
        self.assertTrue(RECIPE_TABLES <= names)
        # tearDown 用に開き直す
        self.setUp()


if __name__ == "__main__":
    unittest.main()
