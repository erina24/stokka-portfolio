// レシピ詳細(UI-010)の型。GET /v1/recipes/{id}?suggestion_id=…(#120、backend/schemas/recipe_detail.py)に合わせています。
// ID はAPIでは数字の文字列です(数値として扱わない)。
// API にはほかの項目もある(タグ・代わりのレシピなど)。画面で使うものだけ書いています。

import type { CookStockUse } from "../cook/types";

/** 登録してあるレシピの材料(レシピマスター。登録人数分の量) */
export type RecipeIngredient = {
  name: string;
  quantity_text: string | null; // 例「1缶」。わからないときは null
};

/** 提案のときの作り方(今日のごはんの no_fire・no_cooking_water と同じ考え) */
export type RecipeMode = "normal" | "no_fire" | "no_cooking_water";

/** 提案から開いたときだけ付く、その1食の情報(§7-5「提案文脈つき詳細」) */
export type RecipeSuggestionContext = {
  suggestion_id: string;
  mode: RecipeMode;
  servings: number; // 提案したときの人数(大人1・子ども0.8 などの合計)
  // その1食を食べる家族の ID(提案したときの保存。古い提案は null)。画面では年齢区分で数えて「大人1人・小学生1人」と出す
  member_ids?: string[] | null;
  stock_uses: CookStockUse[]; // その1食で使う在庫(「作った」で減らす在庫)。期限が近い順・期限なしは最後
  // 提案したときに保存していないものは null(0 や空にしない)。#138 で保存されるようになったら入る
  additional_ingredients: RecipeIngredient[] | null; // 追加で用意するもの
  cooking_water_ml: number | null; // その1食の調理の水
};

export type RecipeDetail = {
  recipe_id: string;
  name: string;
  cooking_minutes: number;
  servings: number; // 登録人数(recipes.servings)
  // DB設計の recipes.cooking_method(非加熱/湯せん/湯沸かし・茹でる・煮る/炒める/電子レンジ)
  cooking_method: string | null;
  cooking_water_ml: number | null; // 登録人数分の調理の水。わからないときは null
  ingredients: RecipeIngredient[];
  steps: string[]; // 作り方(番号の順)
  note: string | null;
  suggestion: RecipeSuggestionContext | null; // suggestion_id なしで開いたときは null
};
