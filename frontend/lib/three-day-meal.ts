import {
  todayErrorMessage,
  type MealSuggestion,
  type MealWater,
  type TodayMealError,
} from "./today-meal";

export { formatMealAudience, isAgeGroupCounts, type AgeGroupCounts } from "./today-meal";

export const mealModes = {
  normal: "制限なし",
  no_fire: "火を使わない",
  no_cooking_water: "調理の水を使わない",
} as const;
export type MealMode = keyof typeof mealModes;
export const mealTimes = { breakfast: "朝", lunch: "昼", dinner: "晩" } as const;
export const mealDays = [1, 2, 3] as const;
type Slot = { day: (typeof mealDays)[number]; meal: keyof typeof mealTimes };
type Quantity = { quantity: number | null; unit_code: string | null };
type Stock = {
  stock_id: string;
  stock_name: string;
  expires_on: string | null;
  calculation_status: "verified" | "unknown";
};
export type PlannedMeal = Slot &
  Pick<
    MealSuggestion,
    | "recipe_id"
    | "suggestion_id"
    | "recipe_name"
    | "servings"
    | "age_group_counts"
    | "nutrition_groups"
    | "no_fire"
    | "no_cooking_water"
  > & {
    alternatives: MealSuggestion["alternatives"];
    cooking_water_ml: number | null;
  };
export type ThreeDayPlan = {
  status: "success" | "partial" | "not_found";
  plan_id: string;
  mode: MealMode;
  requested_meals: 9;
  planned_meals: number;
  member_count: number;
  meals: PlannedMeal[];
  unfilled_slots: (Slot & { reason_code: string })[];
  stock_usage_totals: (Stock & Quantity)[];
  shortages: (Omit<Stock, "stock_id" | "stock_name"> & {
    kind: "stock" | "ingredient" | "recipe";
    stock_id: string | null;
    stock_name: string | null;
    missing_quantity: number | null;
    unit_code: string | null;
    message: string;
  })[];
  water: MealWater & { cooking_required_ml: number | null; cooking_known_ml: number };
  baby_stocks: (Quantity & { subcategory_code: string })[] | null;
  message?: string;
};
const reasons: ReadonlyMap<string, string> = new Map([
  ["INSUFFICIENT_STOCK", "ストックが不足しています"],
  ["INSUFFICIENT_RECIPES", "条件に合う候補がありません"],
  ["EQUIPMENT_CONDITION_VIOLATION", "調理条件に不適合"],
  ["CALCULATION_UNKNOWN", "量を確認してください"],
  ["NO_SELECTION", "選択なし"],
]);
export function mealRows(plan: ThreeDayPlan) {
  return (Object.keys(mealTimes) as Slot["meal"][]).map((time) =>
    mealDays.map((day) => {
      const meal = plan.meals.find((item) => item.day === day && item.meal === time);
      const unfilled = plan.unfilled_slots.find((item) => item.day === day && item.meal === time);
      return {
        meal,
        reason: reasons.get(unfilled?.reason_code ?? "") ?? "未成立の理由を確認できません",
      };
    }),
  );
}
export function babyStockMessage(stocks: ThreeDayPlan["baby_stocks"]) {
  if (stocks === null) return "乳幼児はいません。";
  if (stocks.length === 0) return "対象の備蓄はありません。";
  return null;
}
export type LoadThreeDay = (mode: MealMode) => Promise<ThreeDayPlan>;
// from=disaster: レシピ詳細で下のタブを「災害時」にする目じるし
export function planRecipeHref(recipeId: string, suggestionId?: string) {
  const path = `/recipes/${encodeURIComponent(recipeId)}`;
  return suggestionId
    ? `${path}?suggestion_id=${encodeURIComponent(suggestionId)}&from=disaster`
    : `${path}?from=disaster`;
}

const planErrorMessages = {
  RECIPE_LIMIT_EXCEEDED: "提案回数の上限に達しました。",
  ACCOUNT_NOT_INITIALIZED: "はじめての設定が必要です。表紙から設定を進めてください。",
  STOCK_CONFLICT: "在庫や家族の条件が更新されました。もう一度お試しください。",
  MEAL_AGENT_DISABLED: "いま食事提案を利用できません。",
  MEAL_AGENT_NOT_READY: "いま食事提案を利用できません。",
  timeout: "提案の処理時間を超えました。時間をおいてお試しください。",
  request_failed: "提案を取得できませんでした。時間をおいてお試しください。",
};

export type ThreeDayErrorCode = TodayMealError | keyof typeof planErrorMessages;

export function threeDayErrorMessage(code: ThreeDayErrorCode): string {
  if (Object.hasOwn(planErrorMessages, code)) {
    return planErrorMessages[code as keyof typeof planErrorMessages];
  }
  return todayErrorMessage(code as TodayMealError);
}

export class ThreeDayError extends Error {
  constructor(readonly code: ThreeDayErrorCode) {
    super(code);
  }
}
export async function loadPlan(load: LoadThreeDay, mode: MealMode, previous?: ThreeDayPlan) {
  try {
    return { result: await load(mode), error: undefined };
  } catch (error) {
    return {
      result: previous,
      error: error instanceof ThreeDayError ? error.code : ("network" as const),
    };
  }
}
