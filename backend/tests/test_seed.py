"""初めに入れるデータ(seed.py):JSON の形の確認と、何回入れても同じ中身になること(#33・#42)

DB のテストは、ほかの DB テストと同じく TEST_DATABASE_URL があるときだけ動く。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from seed import DATA_DIR, expand_recipe, load_food_tags, load_item_templates, load_recipes, load_rice_preparations

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def write_tags(rows: list[dict]) -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    with handle:
        json.dump({"food_tags": rows}, handle, ensure_ascii=False)
    return Path(handle.name)


def tag(**overrides) -> dict:
    row = {"code": "test_tag", "name": "テスト", "kind": "ingredient", "group_code": "fish_meat", "sort_order": 1}
    return row | overrides


class FoodTagDataTests(unittest.TestCase):
    def test_bundled_data_is_valid(self):
        rows = load_food_tags(DATA_DIR / "food_tags.json")
        codes = {row["code"] for row in rows}
        # レシピで使っているタグと、代わりのレシピの条件(curry・milk)が入っている
        self.assertTrue({"curry", "fish", "milk", "soy_milk", "spicy", "dessert", "soup"} <= codes)
        # 食物アレルギー表示の義務9品目(令和8年4月から)がそろっている
        self.assertTrue({"shrimp", "cashew", "crab", "walnut", "wheat", "buckwheat", "egg", "dairy", "peanut"} <= codes)

    def test_invalid_rows_are_rejected(self):
        cases = {
            "code": [tag(code="Bad-Code")],
            "重なっ": [tag(), tag(name="べつ")],
            "name": [tag(name="")],
            "kind": [tag(kind="unknown")],
            "group_code": [tag(kind="flavor")],
            "group": [tag(group_code="unknown_group")],
            "sort_order": [tag(sort_order="1")],
        }
        for message, rows in cases.items():
            with self.subTest(message=message):
                path = write_tags(rows)
                try:
                    with self.assertRaisesRegex(ValueError, message):
                        load_food_tags(path)
                finally:
                    path.unlink()


def write_templates(rows: list[dict]) -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    with handle:
        json.dump({"item_templates": rows}, handle, ensure_ascii=False)
    return Path(handle.name)


def template(**overrides) -> dict:
    row = {
        "code": "test_template",
        "name": "テスト缶",
        "category_code": "fish",
        "subcategory_code": None,
        "quantity_type": "count",
        "unit_code": "can",
        "content_amount": None,
        "content_unit": None,
        "is_recommended": False,
        "sort_order": 1,
    }
    return row | overrides


class ItemTemplateDataTests(unittest.TestCase):
    def test_bundled_data_is_valid(self):
        rows = load_item_templates(DATA_DIR / "item_templates.json")
        codes = {row["code"] for row in rows}
        self.assertEqual(len(rows), 99)
        # おすすめの備蓄(11/29 ひとみ):最初から ✓ を付ける18品
        recommended = {row["code"] for row in rows if row["is_recommended"]}
        self.assertEqual(len(recommended), 18)
        self.assertTrue({"water_2l", "packaged_rice_180g", "alpha_rice_plain", "retort_curry_kids"} <= recommended)
        self.assertTrue({"canned_mackerel_water", "frozen_hamburg_steak"} <= codes)
        # 12/1:よくある冷凍野菜(野菜の入るレシピを足すため)
        self.assertTrue({"frozen_spinach", "frozen_edamame", "frozen_broccoli", "frozen_pumpkin", "frozen_green_beans"} <= codes)
        # 並び順が重ならない(画面の並びがぶれないように)
        self.assertEqual(len({row["sort_order"] for row in rows}), len(rows))

    def test_invalid_rows_are_rejected(self):
        cases = {
            "code の形": [template(code="Bad-Code")],
            "重なっ": [template(), template(name="べつ")],
            "name": [template(name="")],
            "category_code": [template(category_code=None)],
            "quantity_type": [template(quantity_type="weight")],
            "unit_code": [template(quantity_type="bulk")],
            "両方": [template(content_amount=200)],
            "0より大きい": [template(content_amount=0, content_unit="g")],
            "g か ml": [template(content_amount=200, content_unit="kg")],
            "is_recommended": [template(is_recommended="yes")],
            "sort_order": [template(sort_order="1")],
        }
        for message, rows in cases.items():
            with self.subTest(message=message):
                path = write_templates(rows)
                try:
                    with self.assertRaisesRegex(ValueError, message):
                        load_item_templates(path)
                finally:
                    path.unlink()


def write_recipes(recipes: list[dict], alternatives: list[dict] | None = None) -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    with handle:
        json.dump({"recipes": recipes, "recipe_alternatives": alternatives or []}, handle, ensure_ascii=False)
    return Path(handle.name)


def recipe(**overrides) -> dict:
    row = {
        "code": "R999",
        "name": "テストのせごはん",
        "servings": 1,
        "cook_minutes": 3,
        "cooking_method": "非加熱",
        "uses_fire": False,
        "uses_microwave": False,
        "uses_cooking_water": False,
        "cooking_water_ml": 0,
        "has_staple": True,
        "has_protein": True,
        "has_vegetable": False,
        "can_be_main_meal": True,
        "steps": ["ごはんにのせる"],
        "tags": ["rice"],
        "note": None,
        "ingredients": [
            {"name": "パックご飯", "from_stock": True, "subcategory_code": "packaged_rice", "amount": 1, "unit_code": "piece"},
            {"name": "しょうゆ(少々)", "from_stock": False, "subcategory_code": None, "amount": None, "unit_code": None},
        ],
    }
    return row | overrides


class RecipeDataTests(unittest.TestCase):
    def test_sweet_flavor_is_on_clearly_sweet_recipes(self):
        # 苦手な味付けの「甘め」(12/10 講師レビュー・12/14 ひとみ決定)。はっきり甘い物だけに付ける(A 案:7個)
        tags = {row["code"]: row for row in load_food_tags(DATA_DIR / "food_tags.json")}
        self.assertEqual((tags["sweet"]["name"], tags["sweet"]["kind"]), ("甘め", "flavor"))
        recipes, _ = load_recipes()
        sweet = {r["code"] for r in recipes if "-" not in r["code"] and "sweet" in r["tags"]}
        self.assertEqual(sweet, {"R011", "R014", "R017", "R018", "R030", "R031", "R039"})

    def test_bundled_data_is_valid(self):
        recipes, alternatives = load_recipes()
        codes = {r["code"] for r in recipes}
        # もとのレシピ66個+ごはんを入れかえた版24個(アルファ米11・冷凍ご飯7・パックご飯6)=90個(12/2)
        self.assertEqual(len(recipes), 90)
        self.assertEqual(sum(1 for c in codes if "-" not in c), 66)
        self.assertEqual(sum(1 for c in codes if c.endswith("-alpha_rice")), 11)
        self.assertEqual(sum(1 for c in codes if c.endswith("-frozen_rice")), 7)
        self.assertEqual(sum(1 for c in codes if c.endswith("-packaged_rice")), 6)
        # 苦手な人の代わりのレシピ(カレー・牛乳)
        self.assertIn(("R014", "R012", "curry"), {(a["recipe_code"], a["alternative_recipe_code"], a["dislike_tag_code"]) for a in alternatives})
        # 火を使わずに主食になるレシピが、9食ちがうメニューを組める数より多い(めやす12個)
        no_fire = [r for r in recipes if r["can_be_main_meal"] and not r["uses_fire"] and not r["uses_microwave"]]
        self.assertGreaterEqual(len(no_fire), 12)

    def test_tags_are_in_food_tags(self):
        tag_codes = {row["code"] for row in load_food_tags()}
        recipes, alternatives = load_recipes()
        self.assertEqual({t for r in recipes for t in r["tags"]} - tag_codes, set())
        self.assertEqual({a["dislike_tag_code"] for a in alternatives} - tag_codes, set())

    def test_alpha_rice_version_is_calculated_from_topping_and_preparation(self):
        recipes, _ = load_recipes()
        rows = {r["code"]: r for r in recipes}
        alpha = rows["R019-alpha_rice"]
        # 具は火なし+アルファ米は水でもどす:火なし・水160ml・時間は長いほう(10分。もどす時間は入れない)
        self.assertEqual(alpha["name"], "肉の缶詰のせごはん(アルファ米)")
        self.assertEqual((alpha["uses_fire"], alpha["uses_microwave"]), (False, False))
        self.assertEqual((alpha["uses_cooking_water"], alpha["cooking_water_ml"], alpha["cook_minutes"]), (True, 160, 10))
        self.assertTrue(alpha["steps"][0].startswith("アルファ米の袋に水を"))
        self.assertEqual(
            [i["subcategory_code"] for i in alpha["ingredients"] if i["from_stock"]], ["alpha_rice", "canned_and_processed_meat"]
        )
        # もとのレシピ(パックご飯)は、そのまま残る
        self.assertEqual(rows["R019"]["ingredients"][0]["subcategory_code"], "packaged_rice")
        # パックご飯は湯せんでも、具が火なしならアルファ米版は火なし(R004 さば味噌煮缶のっけごはん)
        self.assertEqual(rows["R004"]["uses_fire"], True)
        self.assertEqual(rows["R004-alpha_rice"]["uses_fire"], False)

    def test_frozen_rice_version_keeps_topping_fire(self):
        rows = {r["code"]: r for r in load_recipes()[0]}
        gyudon = rows["R008-frozen_rice"]
        # 具は湯せん(火)+冷凍ご飯は電子レンジ:どちらも「使う」・作り方は強いほう(湯せん)
        self.assertEqual((gyudon["uses_fire"], gyudon["uses_microwave"], gyudon["cooking_method"]), (True, True, "湯せん"))

    def test_expand_without_rice_returns_only_the_recipe(self):
        self.assertEqual(expand_recipe(recipe(), load_rice_preparations()), [recipe()])

    def test_invalid_recipes_are_rejected(self):
        cases = {
            "R と3けた": [recipe(code="X1")],
            "重なっ": [recipe(), recipe(name="べつ")],
            "cooking_method": [recipe(cooking_method="オーブン")],
            "uses_cooking_water": [recipe(uses_cooking_water=True)],
            "steps": [recipe(steps=[])],
            "tags": [recipe(tags=["rice", "rice"])],
            "subcategory_code がいります": [recipe(ingredients=[{"name": "缶", "from_stock": True, "subcategory_code": None, "amount": None, "unit_code": None}])],
            "両方": [recipe(ingredients=[{"name": "缶", "from_stock": True, "subcategory_code": "canned_fish_in_oil", "amount": 0.5, "unit_code": None}])],
            "ingredient_index": [recipe(rice={"ingredient_index": 9, "variants": ["alpha_rice"], "topping": {}, "topping_steps": []})],
        }
        for message, rows in cases.items():
            with self.subTest(message=message):
                path = write_recipes(rows)
                try:
                    with self.assertRaisesRegex(ValueError, message):
                        load_recipes(path)
                finally:
                    path.unlink()

    def test_alternatives_must_point_to_recipes(self):
        path = write_recipes([recipe()], [{"recipe_code": "R999", "alternative_recipe_code": "R998", "dislike_tag_code": "curry"}])
        try:
            with self.assertRaisesRegex(ValueError, "recipe_alternatives"):
                load_recipes(path)
        finally:
            path.unlink()


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class SeedFoodTagsDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine

        from database import get_database_url

        config = Config(str(BACKEND_DIR / "alembic.ini"))
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        cls.engine = create_engine(get_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def test_seed_twice_gives_same_rows_and_updates_names(self):
        from sqlalchemy import func, select
        from sqlalchemy.orm import Session

        from models import FoodTag
        from seed import upsert_food_tags

        rows = load_food_tags()
        with Session(self.engine) as session:
            try:
                upsert_food_tags(session, rows)
                upsert_food_tags(session, rows)
                self.assertEqual(session.scalar(select(func.count()).select_from(FoodTag)), len(rows))

                changed = [row | {"name": "さかな"} if row["code"] == "fish" else row for row in rows]
                before = session.scalar(select(FoodTag.updated_at).where(FoodTag.code == "fish"))
                session.commit()  # now() はトランザクションごとに決まるので、区切ってから上書きする
                upsert_food_tags(session, changed)
                session.expire_all()
                fish = session.get(FoodTag, "fish")
                self.assertEqual(fish.name, "さかな")
                self.assertGreater(fish.updated_at, before)
            finally:
                # テストで入れた行を消して、ほかのテストに残さない
                session.rollback()
                session.query(FoodTag).delete()
                session.commit()


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class SeedItemTemplatesDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine

        from database import get_database_url

        config = Config(str(BACKEND_DIR / "alembic.ini"))
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        cls.engine = create_engine(get_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        self.session = Session(self.engine)

    def tearDown(self):
        from models import ItemTemplate

        # テストで入れた行を消して、ほかのテストに残さない
        self.session.rollback()
        self.session.query(ItemTemplate).delete()
        self.session.commit()
        self.session.close()

    def test_seed_twice_gives_same_rows_and_codes_become_ids(self):
        from sqlalchemy import func, select

        from models import Category, ItemTemplate, Subcategory, Unit
        from seed import upsert_item_templates

        rows = load_item_templates()
        upsert_item_templates(self.session, rows)
        upsert_item_templates(self.session, rows)
        count = self.session.scalar(select(func.count()).select_from(ItemTemplate))
        self.assertEqual(count, len(rows))
        recommended = select(func.count()).select_from(ItemTemplate).where(ItemTemplate.is_recommended)
        self.assertEqual(self.session.scalar(recommended), 18)

        water = self.session.scalar(select(ItemTemplate).where(ItemTemplate.code == "water_2l"))
        self.assertEqual(self.session.get(Category, water.category_id).code, "drinks")
        self.assertEqual(self.session.get(Subcategory, water.subcategory_id).code, "drinking_water")
        self.assertEqual(self.session.get(Unit, water.unit_id).code, "bottle")
        self.assertEqual(water.content_unit, "ml")

        # 小分類がない物(ジャム)と、大袋(単位なし)も入る
        jam = self.session.scalar(select(ItemTemplate).where(ItemTemplate.code == "jam"))
        self.assertIsNone(jam.subcategory_id)
        bulk = self.session.scalar(select(ItemTemplate).where(ItemTemplate.quantity_type == "bulk").limit(1))
        self.assertIsNone(bulk.unit_id)

    def test_seed_updates_rows_with_same_code(self):
        from sqlalchemy import select

        from models import ItemTemplate
        from seed import upsert_item_templates

        rows = load_item_templates()
        upsert_item_templates(self.session, rows)
        before = self.session.scalar(select(ItemTemplate).where(ItemTemplate.code == "water_2l"))
        before_id, before_updated = before.id, before.updated_at
        self.session.commit()  # now() はトランザクションごとに決まるので、区切ってから上書きする

        changed = [row | {"name": "水 2リットル"} if row["code"] == "water_2l" else row for row in rows]
        upsert_item_templates(self.session, changed)
        self.session.expire_all()
        water = self.session.scalar(select(ItemTemplate).where(ItemTemplate.code == "water_2l"))
        # 同じ code は同じ行のまま(在庫がひな形の id を持っているので、id が変わらないこと)
        self.assertEqual(water.id, before_id)
        self.assertEqual(water.name, "水 2リットル")
        self.assertGreater(water.updated_at, before_updated)

    def test_unknown_codes_and_wrong_subcategory_are_rejected(self):
        from seed import upsert_item_templates

        cases = {
            "category_code が DB": template(category_code="no_such_category"),
            "subcategory_code が DB": template(subcategory_code="no_such_subcategory"),
            "unit_code が DB": template(unit_code="no_such_unit"),
            # 水の小分類を魚の大分類に入れようとする
            "大分類に入っていません": template(subcategory_code="drinking_water"),
        }
        for message, row in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    upsert_item_templates(self.session, [row])



@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL がないのでスキップ")
class SeedRecipesDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine

        from database import get_database_url

        config = Config(str(BACKEND_DIR / "alembic.ini"))
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        cls.engine = create_engine(get_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        from sqlalchemy.orm import Session

        from seed import upsert_food_tags

        self.session = Session(self.engine)
        upsert_food_tags(self.session, load_food_tags())

    def tearDown(self):
        from models import FoodTag, Recipe

        # テストで入れた行を消して、ほかのテストに残さない(材料・タグ・代わりは CASCADE で消える)
        self.session.rollback()
        self.session.query(Recipe).delete()
        self.session.query(FoodTag).delete()
        self.session.commit()
        self.session.close()

    def test_seed_twice_gives_same_rows_and_ids(self):
        from sqlalchemy import func, select

        from models import AppSetting, Recipe, RecipeAlternative, RecipeIngredient, RecipeTag
        from seed import upsert_recipes

        recipes, alternatives = load_recipes()
        upsert_recipes(self.session, recipes, alternatives)
        self.assertEqual(self.session.get(AppSetting, "recipe_master_generation").value, 1)
        first_ids = dict(self.session.execute(select(Recipe.code, Recipe.id)).all())
        upsert_recipes(self.session, recipes, alternatives)
        self.assertEqual(self.session.get(AppSetting, "recipe_master_generation").value, 2)
        count = lambda model: self.session.scalar(select(func.count()).select_from(model))  # noqa: E731
        self.assertEqual(count(Recipe), 90)
        # 材料・タグは入れ直すので、2回入れても数は同じ
        self.assertEqual(count(RecipeIngredient), sum(len(r["ingredients"]) for r in recipes))
        self.assertEqual(count(RecipeTag), sum(len(r["tags"]) for r in recipes))
        self.assertEqual(count(RecipeAlternative), len(alternatives))
        # code で上書きするので、ID は変わらない(提案・「作った」の記録がレシピの ID を見ているため)
        self.assertEqual(dict(self.session.execute(select(Recipe.code, Recipe.id)).all()), first_ids)

    def test_recipe_seed_generation_rolls_back_with_recipe_changes(self):
        from sqlalchemy import func, select

        from models import AppSetting, Recipe
        from seed import upsert_recipes

        upsert_recipes(self.session, *load_recipes())
        self.assertEqual(self.session.get(AppSetting, "recipe_master_generation").value, 1)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(Recipe)), 90)

        self.session.rollback()
        self.session.expire_all()
        self.assertIsNone(self.session.get(AppSetting, "recipe_master_generation"))
        self.assertEqual(self.session.scalar(select(func.count()).select_from(Recipe)), 0)

    def test_invalid_recipe_generation_aborts_seed_update(self):
        from models import AppSetting
        from seed import upsert_recipes

        self.session.add(AppSetting(key="recipe_master_generation", value=0, note="test invalid generation"))
        self.session.flush()
        with self.assertRaisesRegex(RuntimeError, "recipe_master_generation"):
            upsert_recipes(self.session, *load_recipes())
        self.session.rollback()

    def test_codes_become_ids_and_amounts_without_unit_are_empty(self):
        from sqlalchemy import select

        from models import Recipe, RecipeIngredient, Subcategory, Unit
        from seed import upsert_recipes

        upsert_recipes(self.session, *load_recipes())
        alpha = self.session.scalar(select(Recipe).where(Recipe.code == "R019-alpha_rice"))
        self.assertEqual((alpha.uses_fire, alpha.cooking_water_ml), (False, 160))
        rice = self.session.scalars(select(RecipeIngredient).where(RecipeIngredient.recipe_id == alpha.id)).first()
        self.assertEqual(self.session.get(Subcategory, rice.subcategory_id).code, "alpha_rice")
        self.assertEqual(self.session.get(Unit, rice.unit_id).code, "bag")
        # g の量は名前に書いて、量・単位は空(在庫の単位に直せないので、自動では減らさない)
        corn = self.session.scalars(
            select(RecipeIngredient).join(Recipe).where(Recipe.code == "R002", RecipeIngredient.name.like("パスタ%"))
        ).one()
        self.assertEqual((corn.name, corn.amount, corn.unit_id), ("パスタ(100g)", None, None))

    def test_unknown_subcategory_is_rejected(self):
        from seed import upsert_recipes

        bad = recipe(ingredients=[{"name": "なにか", "from_stock": True, "subcategory_code": "no_such_sub", "amount": None, "unit_code": None}])
        with self.assertRaisesRegex(ValueError, "subcategory_code が DB"):
            upsert_recipes(self.session, [bad], [])


if __name__ == "__main__":
    unittest.main()
