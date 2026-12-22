import { ApiError, apiFetch } from "../apiClient";
import type { CookStockUse } from "../cook/types";
import { STOCK_API_MODE, readMockStocks } from "../stock/api";
import { compareByExpiry, isUsedUp } from "../stock/expiry";
import type { Stock } from "../stock/types";
import type { RecipeDetail } from "./types";

// レシピ詳細(UI-010)の呼び出し口。画面はここの関数だけを使う。
// 切り替えは在庫と同じ NEXT_PUBLIC_STOCK_API("mock" が既定 / "api")。
// - api: GET /v1/recipes/{id}?suggestion_id=…(API設計 §7-5、#120)
// - mock: 見本のレシピ(モック v1.0 の「サバ缶の炊き込みごはん」)と、お試しデータの在庫を使う

export { ApiError };

export type RecipeApi = {
  getRecipe(recipeId: string, suggestionId: string | null): Promise<RecipeDetail>;
};

export const httpRecipeApi: RecipeApi = {
  async getRecipe(recipeId, suggestionId) {
    const query = suggestionId ? `?suggestion_id=${encodeURIComponent(suggestionId)}` : "";
    const res = await apiFetch<RecipeDetail>(`/v1/recipes/${encodeURIComponent(recipeId)}${query}`);
    return res.body;
  },
};

// ---- モック版 ----
// 見本のレシピ。今日のごはんの表示例(lib/today-meal.mock.ts)と同じ ID・名前にして、
// 文言はモック v1.0(#104)のレシピ詳細にそろえている。
// suggestionServings は、今日のごはんの表示例の「何人分」と同じにしている。
// usesStock: false は、今日のごはんの表示例で「使う備蓄」がない候補(903)。
type MockRecipe = Omit<RecipeDetail, "recipe_id" | "suggestion"> & {
  suggestionServings: number;
  additional: RecipeDetail["ingredients"];
  usesStock?: false;
};
const MOCK_RECIPES: Record<string, MockRecipe> = {
  "901": {
    name: "サバ缶の炊き込みごはん",
    cooking_minutes: 20,
    servings: 2,
    cooking_method: "電子レンジ",
    cooking_water_ml: 0,
    ingredients: [
      { name: "サバ水煮缶", quantity_text: "1缶" },
      { name: "パックごはん", quantity_text: "2個" },
    ],
    steps: [
      "パックごはんを表示どおりに温めます。",
      "サバをほぐし、しょうが・しょうゆと一緒にごはんに混ぜます。",
      "器に盛り、小ねぎを添えます。",
    ],
    note: null,
    suggestionServings: 1,
    additional: [{ name: "しょうが・しょうゆ・小ねぎ", quantity_text: null }],
  },
  "902": {
    name: "ツナと豆のサラダ",
    cooking_minutes: 10,
    servings: 1,
    cooking_method: "非加熱",
    cooking_water_ml: 0,
    ingredients: [
      { name: "ツナ缶", quantity_text: "1缶" },
      { name: "豆の缶詰", quantity_text: "1缶" },
    ],
    steps: ["水気を切り、器で合わせます。"],
    note: null,
    suggestionServings: 1.8,
    additional: [],
  },
  "903": {
    name: "コーンとわかめの混ぜごはん",
    cooking_minutes: 5,
    servings: 1,
    cooking_method: "非加熱",
    cooking_water_ml: 0,
    ingredients: [
      { name: "加熱せず食べられる表示のごはん", quantity_text: "1食分" },
      { name: "コーン缶・わかめふりかけ", quantity_text: "各適量" },
    ],
    steps: [
      "加熱せず食べられる商品の表示を確認し、ごはんを器に盛ります。",
      "水気を切ったコーンと、わかめふりかけを混ぜます。",
    ],
    note: null,
    suggestionServings: 1.8,
    additional: [],
    usesStock: false,
  },
  "904": {
    name: "豆とコーンの混ぜごはん",
    cooking_minutes: 5,
    servings: 1,
    cooking_method: null,
    cooking_water_ml: null,
    ingredients: [
      { name: "パックごはん", quantity_text: "1個" },
      { name: "豆の缶詰・コーン缶", quantity_text: "各適量" },
    ],
    steps: ["ごはんを商品表示どおりに温めます。", "水気を切った豆とコーンを混ぜます。"],
    note: null,
    suggestionServings: 0.8,
    additional: [],
  },
};

/**
 * お試しデータの在庫から「この1食で使う在庫」を作る(本物は提案したときにサーバーが決める)。
 * 残っている在庫のうち期限が近い数で管理の物を2つ(1つ目は1つ、2つ目は2つ使う)と、大袋を1つ。
 * 2つ目は数がたりないときの表示も見られるように、2つ使うことにしている。
 */
export function mockStockUses(stocks: Stock[]): CookStockUse[] {
  const usable = [...stocks].filter((s) => !isUsedUp(s)).sort(compareByExpiry);
  const counts = usable.filter((s) => s.quantity_type === "count").slice(0, 2);
  const bulk = usable.filter((s) => s.quantity_type === "bulk").slice(0, 1);
  return [...counts, ...bulk].map((s) => ({
    stock_id: s.id,
    stock_version: s.version,
    stock_name: s.name,
    expires_on: s.expires_on,
    expiry_precision: s.expiry_precision,
    quantity: s.quantity_type === "count" ? (s === counts[0] ? 1 : 2) : null,
    unit_code: s.unit_code,
    calculation_status: "verified",
  }));
}

export const mockRecipeApi: RecipeApi = {
  async getRecipe(recipeId, suggestionId) {
    await new Promise((r) => setTimeout(r, 200));
    const found = MOCK_RECIPES[recipeId];
    if (!found) throw new ApiError(404, "RESOURCE_NOT_FOUND", "見つかりません");
    const { suggestionServings, additional, usesStock, ...recipe } = found;
    return {
      ...recipe,
      recipe_id: recipeId,
      suggestion: suggestionId
        ? {
            suggestion_id: suggestionId,
            mode: "normal",
            servings: suggestionServings,
            member_ids: null, // お試しデータには家族がないので、人数のタグは出さない
            stock_uses: usesStock === false ? [] : mockStockUses(readMockStocks()),
            additional_ingredients: additional,
            cooking_water_ml: null,
          }
        : null,
    };
  },
};

export const recipeApi: RecipeApi = STOCK_API_MODE === "api" ? httpRecipeApi : mockRecipeApi;
