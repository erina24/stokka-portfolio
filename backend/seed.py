"""初めに入れるデータ(マスター)を DB に入れる(#33・#42)

使い方(マイグレーションのあとに1回):
    docker compose exec backend python seed.py

- データは backend/data/ の JSON。マイグレーションとは分けて、データだけ直せるようにする(11/29 ゆり・ひとみ)
- 何回動かしても同じ中身になる:同じ code の行は上書きし、新しい code は足す
- JSON から消した行は、DB から消さない(レシピのタグ・家族の苦手な物がつながっていることがあるため)
- 苦手な物の候補とレシピのタグ(food_tags)・ひな形(item_templates)・レシピ(recipes・#33)
- レシピは、ごはんの用意(rice_preparations.json)と組み合わせた版も足す(12/2 ゆりさんと合意)。
  もとのデータは「具」と「ごはんの用意」を分けて持ち、ここで火・電子レンジ・時間・水・材料を計算する
- ひな形の分類・単位は code で書き、DB の id に置きかえて入れる(分類の表はマイグレーションで入っている)
- Stripe の値段の ID は、環境変数から plans に入れる(seed_prices.py・#40)
"""

import json
import re
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
FOOD_TAG_KINDS = {"ingredient", "flavor", "other"}
FOOD_TAG_GROUPS = {"vegetables_mushrooms", "fish_meat", "egg_dairy_soy", "fruit_nuts", "snacks_other"}
CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,29}$")
TEMPLATE_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,49}$")  # item_templates.code は varchar(50)
QUANTITY_TYPES = {"count", "bulk"}
CONTENT_UNITS = {"g", "ml"}
RECIPE_CODE_PATTERN = re.compile(r"R[0-9]{3}")  # 展開した版は「R019-alpha_rice」
# DB の CHECK と同じ。「電子レンジ」はマイグレーションで足してもらう(12/2 ぱんさんに相談)
COOKING_METHODS = {"非加熱": 0, "電子レンジ": 1, "湯せん": 2, "湯沸かし・茹でる・煮る": 3, "炒める": 4}
RECIPE_FLAGS = ("uses_fire", "uses_microwave", "uses_cooking_water", "has_staple", "has_protein", "has_vegetable", "can_be_main_meal")


def load_food_tags(path: Path = DATA_DIR / "food_tags.json") -> list[dict]:
    """JSON を読んで、DB に入れる前に形を確かめる。おかしければ ValueError"""
    rows = json.loads(path.read_text(encoding="utf-8"))["food_tags"]
    seen: set[str] = set()
    for row in rows:
        code = row.get("code", "")
        if not CODE_PATTERN.match(code):
            raise ValueError(f"food_tags の code の形が正しくありません: {code!r}")
        if code in seen:
            raise ValueError(f"food_tags の code が重なっています: {code}")
        seen.add(code)
        if not row.get("name") or len(row["name"]) > 20:
            raise ValueError(f"food_tags の name は1〜20文字にしてください: {code}")
        if row.get("kind") not in FOOD_TAG_KINDS:
            raise ValueError(f"food_tags の kind が正しくありません: {code}")
        group = row.get("group_code")
        if group is not None and (row["kind"] != "ingredient" or group not in FOOD_TAG_GROUPS):
            raise ValueError(f"food_tags の group_code は、食材だけ・5つのグループのどれかにしてください: {code}")
        if not isinstance(row.get("sort_order"), int):
            raise ValueError(f"food_tags の sort_order は数にしてください: {code}")
    return rows


def upsert_food_tags(session, rows: list[dict]) -> int:
    """同じ code は上書き、新しい code は足す。入れた行の数を返す"""
    from sqlalchemy import func
    from sqlalchemy.dialects.postgresql import insert

    from models import FoodTag

    columns = ["code", "name", "kind", "group_code", "sort_order"]
    values = [{key: row.get(key) for key in columns} for row in rows]
    statement = insert(FoodTag).values(values)
    statement = statement.on_conflict_do_update(
        index_elements=[FoodTag.code],
        # 上書きのときは、表の onupdate(updated_at を今の日時にする)が効かないので、ここで入れる
        set_={key: statement.excluded[key] for key in columns if key != "code"} | {"updated_at": func.now()},
    )
    session.execute(statement)
    return len(values)


def load_item_templates(path: Path = DATA_DIR / "item_templates.json") -> list[dict]:
    """ひな形の JSON を読んで、DB に入れる前に形を確かめる。おかしければ ValueError

    分類・単位の code が DB にあるかは、入れるとき(upsert_item_templates)に確かめる
    """
    rows = json.loads(path.read_text(encoding="utf-8"))["item_templates"]
    seen: set[str] = set()
    for row in rows:
        code = row.get("code", "")
        if not TEMPLATE_CODE_PATTERN.match(code):
            raise ValueError(f"item_templates の code の形が正しくありません: {code!r}")
        if code in seen:
            raise ValueError(f"item_templates の code が重なっています: {code}")
        seen.add(code)
        if not row.get("name") or len(row["name"]) > 50:
            raise ValueError(f"item_templates の name は1〜50文字にしてください: {code}")
        if not row.get("category_code"):
            raise ValueError(f"item_templates の category_code がありません: {code}")
        if row.get("quantity_type") not in QUANTITY_TYPES:
            raise ValueError(f"item_templates の quantity_type は count か bulk にしてください: {code}")
        # 在庫の API と同じ考え:数で持つ物は単位がいる/大袋は残量で持つので単位を持たない
        if (row["quantity_type"] == "count") != (row.get("unit_code") is not None):
            raise ValueError(f"item_templates の unit_code は、count のときだけ入れてください: {code}")
        amount, unit = row.get("content_amount"), row.get("content_unit")
        if (amount is None) != (unit is None):
            raise ValueError(f"item_templates の content_amount と content_unit は、両方入れるか両方空にしてください: {code}")
        if amount is not None and (isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0):
            raise ValueError(f"item_templates の content_amount は0より大きい数にしてください: {code}")
        if unit is not None and unit not in CONTENT_UNITS:
            raise ValueError(f"item_templates の content_unit は g か ml にしてください: {code}")
        if not isinstance(row.get("is_recommended"), bool):
            raise ValueError(f"item_templates の is_recommended は true か false にしてください: {code}")
        if not isinstance(row.get("sort_order"), int) or isinstance(row["sort_order"], bool):
            raise ValueError(f"item_templates の sort_order は数にしてください: {code}")
    return rows


def upsert_item_templates(session, rows: list[dict]) -> int:
    """分類・単位の code を id にして、同じ code は上書き、新しい code は足す。入れた行の数を返す

    小分類が大分類に入っていないと、ひな形の API(#72)がエラーになるので、ここで止める
    """
    from sqlalchemy import func, select
    from sqlalchemy.dialects.postgresql import insert

    from models import Category, ItemTemplate, Subcategory, Unit

    categories = dict(session.execute(select(Category.code, Category.id)).all())
    subcategories = {
        code: (sub_id, category_id)
        for code, sub_id, category_id in session.execute(
            select(Subcategory.code, Subcategory.id, Subcategory.category_id)
        )
    }
    units = dict(session.execute(select(Unit.code, Unit.id)).all())

    values = []
    for row in rows:
        code = row["code"]
        category_id = categories.get(row["category_code"])
        if category_id is None:
            raise ValueError(f"item_templates の category_code が DB にありません: {code} {row['category_code']}")
        subcategory_id = None
        if row.get("subcategory_code") is not None:
            if row["subcategory_code"] not in subcategories:
                raise ValueError(f"item_templates の subcategory_code が DB にありません: {code} {row['subcategory_code']}")
            subcategory_id, parent_id = subcategories[row["subcategory_code"]]
            if parent_id != category_id:
                raise ValueError(f"item_templates の小分類が大分類に入っていません: {code}")
        unit_id = None
        if row.get("unit_code") is not None:
            unit_id = units.get(row["unit_code"])
            if unit_id is None:
                raise ValueError(f"item_templates の unit_code が DB にありません: {code} {row['unit_code']}")
        values.append(
            {
                "code": code,
                "name": row["name"],
                "category_id": category_id,
                "subcategory_id": subcategory_id,
                "quantity_type": row["quantity_type"],
                "content_amount": row.get("content_amount"),
                "content_unit": row.get("content_unit"),
                "unit_id": unit_id,
                "is_recommended": row["is_recommended"],
                "sort_order": row["sort_order"],
            }
        )

    statement = insert(ItemTemplate).values(values)
    statement = statement.on_conflict_do_update(
        index_elements=[ItemTemplate.code],
        set_={key: statement.excluded[key] for key in values[0] if key != "code"} | {"updated_at": func.now()},
    )
    session.execute(statement)
    return len(values)


def _check_ingredient(ingredient: dict, where: str) -> None:
    name = ingredient.get("name")
    if not name or len(name) > 50:
        raise ValueError(f"材料の name は1〜50文字にしてください: {where}")
    if not isinstance(ingredient.get("from_stock"), bool):
        raise ValueError(f"材料の from_stock は true か false にしてください: {where}")
    if ingredient["from_stock"] and not ingredient.get("subcategory_code"):
        raise ValueError(f"在庫から使う材料には subcategory_code がいります: {where}")
    amount, unit = ingredient.get("amount"), ingredient.get("unit_code")
    if (amount is None) != (unit is None):
        raise ValueError(f"材料の amount と unit_code は、両方入れるか両方空にしてください: {where}")
    if amount is not None and (isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0):
        raise ValueError(f"材料の amount は0より大きい数にしてください: {where}")


def _check_recipe(recipe: dict) -> None:
    code = recipe.get("code", "")
    if not recipe.get("name") or len(recipe["name"]) > 50:
        raise ValueError(f"recipes の name は1〜50文字にしてください: {code}")
    if recipe.get("cooking_method") not in COOKING_METHODS:
        raise ValueError(f"recipes の cooking_method が正しくありません: {code}")
    for flag in RECIPE_FLAGS:
        if not isinstance(recipe.get(flag), bool):
            raise ValueError(f"recipes の {flag} は true か false にしてください: {code}")
    for key in ("servings", "cook_minutes", "cooking_water_ml"):
        value = recipe.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0 or (key == "servings" and value == 0):
            raise ValueError(f"recipes の {key} は0以上の数にしてください(servings は1以上): {code}")
    # 調理の水を使わないレシピは、水の量も 0(DB の CHECK と同じ)
    if recipe["uses_cooking_water"] != (recipe["cooking_water_ml"] > 0):
        raise ValueError(f"recipes の uses_cooking_water と cooking_water_ml が合っていません: {code}")
    steps = recipe.get("steps")
    if not isinstance(steps, list) or not steps or not all(isinstance(s, str) and s for s in steps):
        raise ValueError(f"recipes の steps は文の配列にしてください: {code}")
    tags = recipe.get("tags")
    if not isinstance(tags, list) or len(tags) != len(set(tags)) or not all(isinstance(c, str) and CODE_PATTERN.fullmatch(c) for c in tags):
        raise ValueError(f"recipes の tags はタグの code の配列にしてください(重ならない): {code}")
    ingredients = recipe.get("ingredients")
    if not isinstance(ingredients, list) or not ingredients:
        raise ValueError(f"recipes の ingredients がありません: {code}")
    for index, ingredient in enumerate(ingredients):
        _check_ingredient(ingredient, f"{code} の {index + 1} 番目")


def load_rice_preparations(path: Path = DATA_DIR / "rice_preparations.json") -> dict[str, dict]:
    """ごはんの用意(アルファ米・冷凍ご飯・パックご飯)を読む。code → 中身"""
    rows = json.loads(path.read_text(encoding="utf-8"))["preparations"]
    preparations: dict[str, dict] = {}
    for row in rows:
        code = row.get("code", "")
        if not CODE_PATTERN.fullmatch(code) or code in preparations:
            raise ValueError(f"rice_preparations の code が正しくないか、重なっています: {code!r}")
        if row.get("cooking_method") not in COOKING_METHODS:
            raise ValueError(f"rice_preparations の cooking_method が正しくありません: {code}")
        _check_ingredient(row.get("ingredient") or {}, f"ごはんの用意 {code}")
        preparations[code] = row
    return preparations


def expand_recipe(recipe: dict, preparations: dict[str, dict]) -> list[dict]:
    """もとのレシピと、ごはんの用意を入れかえた版を返す(rice がないレシピは、もとの1つだけ)

    火・電子レンジ:どちらかが使えば「使う」/作り方:強いほう/時間:長いほう/水:足し算/
    材料:ごはんを入れかえる/手順:ごはんの用意 → 具/注意書き:具の注意 → ごはんの注意
    """
    base = {key: value for key, value in recipe.items() if key != "rice"}
    rice = recipe.get("rice")
    if rice is None:
        return [base]
    topping = rice["topping"]
    rows = [base]
    for prep_code in rice["variants"]:
        prep = preparations.get(prep_code)
        if prep is None:
            raise ValueError(f"ごはんの用意 {prep_code} がありません: {recipe['code']}")
        water = topping["cooking_water_ml"] + prep["cooking_water_ml"]
        methods = [topping["cooking_method"], prep["cooking_method"]]
        ingredients = list(recipe["ingredients"])
        ingredients[rice["ingredient_index"]] = prep["ingredient"]
        notes = [note for note in (rice.get("topping_note"), prep.get("note")) if note]
        rows.append(
            base
            | {
                "code": f"{recipe['code']}-{prep_code}",
                "name": f"{recipe['name']}({prep['label']})",
                "uses_fire": topping["uses_fire"] or prep["uses_fire"],
                "uses_microwave": topping["uses_microwave"] or prep["uses_microwave"],
                "cooking_method": max(methods, key=COOKING_METHODS.__getitem__),
                "cook_minutes": max(topping["cook_minutes"], prep["cook_minutes"]),
                "uses_cooking_water": water > 0,
                "cooking_water_ml": water,
                "steps": prep["steps"] + rice["topping_steps"],
                "ingredients": ingredients,
                "note": "/".join(notes) or None,
            }
        )
    return rows


def load_recipes(
    path: Path = DATA_DIR / "recipes.json", rice_path: Path = DATA_DIR / "rice_preparations.json"
) -> tuple[list[dict], list[dict]]:
    """レシピを読んで、ごはんの用意を入れかえた版まで広げて確かめる。(レシピ, 代わりのレシピ) を返す"""
    data = json.loads(path.read_text(encoding="utf-8"))
    preparations = load_rice_preparations(rice_path)
    recipes: list[dict] = []
    for recipe in data["recipes"]:
        if not RECIPE_CODE_PATTERN.fullmatch(recipe.get("code", "")):
            raise ValueError(f"recipes の code は R と3けたの数にしてください: {recipe.get('code')!r}")
        rice = recipe.get("rice")
        if rice is not None:
            index = rice.get("ingredient_index")
            if not isinstance(index, int) or not 0 <= index < len(recipe.get("ingredients", [])):
                raise ValueError(f"rice の ingredient_index が正しくありません: {recipe['code']}")
        recipes += expand_recipe(recipe, preparations)
    seen: set[str] = set()
    for recipe in recipes:
        if recipe["code"] in seen:
            raise ValueError(f"recipes の code が重なっています: {recipe['code']}")
        seen.add(recipe["code"])
        _check_recipe(recipe)
    alternatives = data.get("recipe_alternatives", [])
    for alt in alternatives:
        if alt["recipe_code"] not in seen or alt["alternative_recipe_code"] not in seen:
            raise ValueError(f"recipe_alternatives にない code があります: {alt}")
        if alt["recipe_code"] == alt["alternative_recipe_code"]:
            raise ValueError(f"recipe_alternatives で同じレシピを指しています: {alt}")
    return recipes, alternatives


def upsert_recipes(session, recipes: list[dict], alternatives: list[dict]) -> int:
    """レシピは code で上書き・新しい code は足す。材料・タグ・代わりのレシピは、入れるレシピの分を入れ直す

    材料の小分類・単位・タグが DB にないときは止める。JSON から消したレシピは DB から消さない
    (提案・「作った」の記録がレシピを見ているため)
    """
    from sqlalchemy import delete, func, select
    from sqlalchemy.dialects.postgresql import insert

    from models import FoodTag, Recipe, RecipeAlternative, RecipeIngredient, RecipeTag, Subcategory, Unit
    from services.recipe_master_generation import bump_recipe_master_generation

    subcategories = {
        code: (sub_id, category_id)
        for code, sub_id, category_id in session.execute(select(Subcategory.code, Subcategory.id, Subcategory.category_id))
    }
    units = dict(session.execute(select(Unit.code, Unit.id)).all())
    tag_codes = set(session.scalars(select(FoodTag.code)))

    columns = ["code", "name", "servings", "cook_minutes", "steps", "cooking_method", "cooking_water_ml", "note", *RECIPE_FLAGS]
    values = [{key: recipe.get(key) for key in columns} for recipe in recipes]
    statement = insert(Recipe).values(values)
    statement = statement.on_conflict_do_update(
        index_elements=[Recipe.code],
        set_={key: statement.excluded[key] for key in columns if key != "code"} | {"updated_at": func.now()},
    )
    session.execute(statement)
    ids = dict(session.execute(select(Recipe.code, Recipe.id).where(Recipe.code.in_([r["code"] for r in recipes]))).all())

    # 材料・タグ・代わりのレシピは、入れるレシピの分を消してから入れ直す(ほかの表からは見られていない)
    recipe_ids = list(ids.values())
    session.execute(delete(RecipeIngredient).where(RecipeIngredient.recipe_id.in_(recipe_ids)))
    session.execute(delete(RecipeTag).where(RecipeTag.recipe_id.in_(recipe_ids)))
    session.execute(delete(RecipeAlternative).where(RecipeAlternative.recipe_id.in_(recipe_ids)))
    ingredient_rows, tag_rows = [], []
    for recipe in recipes:
        code = recipe["code"]
        for ingredient in recipe["ingredients"]:
            sub = ingredient.get("subcategory_code")
            if sub is not None and sub not in subcategories:
                raise ValueError(f"材料の subcategory_code が DB にありません: {code} {sub}")
            unit = ingredient.get("unit_code")
            if unit is not None and unit not in units:
                raise ValueError(f"材料の unit_code が DB にありません: {code} {unit}")
            ingredient_rows.append(
                {
                    "recipe_id": ids[code],
                    "name": ingredient["name"],
                    "from_stock": ingredient["from_stock"],
                    "subcategory_id": subcategories[sub][0] if sub else None,
                    "category_id": subcategories[sub][1] if sub else None,
                    "amount": ingredient.get("amount"),
                    "unit_id": units[unit] if unit else None,
                }
            )
        for tag in recipe["tags"]:
            if tag not in tag_codes:
                raise ValueError(f"recipes の tags が food_tags にありません: {code} {tag}")
            tag_rows.append({"recipe_id": ids[code], "tag_code": tag})
    session.execute(insert(RecipeIngredient).values(ingredient_rows))
    session.execute(insert(RecipeTag).values(tag_rows))
    alt_rows = []
    for alt in alternatives:
        tag = alt.get("dislike_tag_code")
        if tag is not None and tag not in tag_codes:
            raise ValueError(f"recipe_alternatives の dislike_tag_code が food_tags にありません: {alt}")
        alt_rows.append(
            {"recipe_id": ids[alt["recipe_code"]], "alternative_recipe_id": ids[alt["alternative_recipe_code"]], "dislike_tag_code": tag}
        )
    if alt_rows:
        session.execute(insert(RecipeAlternative).values(alt_rows))
    bump_recipe_master_generation(session)
    return len(values)


def main() -> None:
    # database.py は import したときに DATABASE_URL を読むので、ここで import する
    from database import SessionLocal

    from seed_prices import read_price_ids, update_price_ids

    food_tags = load_food_tags()
    item_templates = load_item_templates()
    recipes, alternatives = load_recipes()
    price_ids = read_price_ids()
    with SessionLocal() as session, session.begin():
        tag_count = upsert_food_tags(session, food_tags)
        template_count = upsert_item_templates(session, item_templates)
        # レシピのタグは food_tags を見るので、food_tags のあとに入れる
        recipe_count = upsert_recipes(session, recipes, alternatives)
        price_count = update_price_ids(session, price_ids)
    print(f"food_tags: {tag_count} 行を入れました(同じ code は上書き)")
    print(f"item_templates: {template_count} 行を入れました(同じ code は上書き)")
    print(f"recipes: {recipe_count} 行を入れました(ごはんの入れかえの版をふくむ・同じ code は上書き)")
    # price ID の値は出さない(どのプランに入れたかだけ)
    if price_ids:
        print(f"plans: {price_count} 行に Stripe の値段の ID を入れました({', '.join(price_ids)})")
    else:
        print("plans: STRIPE_PRICE_ID_LIGHT などが空なので、Stripe の値段の ID は入れませんでした")


if __name__ == "__main__":
    main()
