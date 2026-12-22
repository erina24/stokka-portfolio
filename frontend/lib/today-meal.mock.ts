import type {
  LoadTodayMeal,
  MealSuggestion,
  TodayMealError,
  TodayMealResponse,
} from "./today-meal";

const first: MealSuggestion = {
  suggestion_id: "601",
  recipe_id: "901",
  recipe_name: "サバ缶の炊き込みごはん",
  servings: 1,
  age_group_counts: { adult: 1, elementary: 0, preschool: 0 },
  cooking_minutes: 20,
  reason: "期限が近いサバ缶を使う一品です。しょうがを添えて、さっぱりと。",
  nutrition_groups: ["staple", "protein", "vegetable"],
  no_fire: false,
  no_cooking_water: false,
  stock_uses: [
    {
      stock_id: "101",
      stock_version: 1,
      stock_name: "サバ水煮缶",
      expires_on: "2027-07-31",
      expiry_precision: "month",
      quantity: 1,
      unit_code: "can",
      calculation_status: "verified",
    },
  ],
  additional_ingredients: [{ name: "しょうが", quantity_text: "少々" }],
  alternatives: [
    {
      member_ids: ["402"],
      display_reason: "魚が苦手な人はこちら",
      recipe_id: "904",
      recipe_name: "豆とコーンの混ぜごはん",
      servings: 0.8,
      age_group_counts: { adult: 0, elementary: 0, preschool: 1 },
    },
  ],
};
const second: MealSuggestion = {
  suggestion_id: "602",
  recipe_id: "902",
  recipe_name: "ツナと豆のサラダ",
  servings: 1.8,
  age_group_counts: { adult: 1, elementary: 1, preschool: 0 },
  cooking_minutes: 10,
  reason: "備蓄のツナと豆を使えます。",
  nutrition_groups: ["protein", "vegetable"],
  no_fire: true,
  no_cooking_water: true,
  stock_uses: [
    {
      stock_id: "102",
      stock_version: 1,
      stock_name: "ツナ缶",
      expires_on: null,
      expiry_precision: null,
      quantity: null,
      unit_code: "can",
      calculation_status: "unknown",
    },
  ],
  additional_ingredients: [{ name: "豆", quantity_text: null }],
  alternatives: [],
};
const third: MealSuggestion = {
  suggestion_id: "603",
  recipe_id: "903",
  recipe_name: "コーンとわかめの混ぜごはん",
  servings: 1.8,
  age_group_counts: { adult: 1, elementary: 1, preschool: 0 },
  cooking_minutes: 5,
  reason: "火を使わずに備蓄を活用できます。",
  nutrition_groups: ["staple", "vegetable"],
  no_fire: true,
  no_cooking_water: true,
  stock_uses: [],
  additional_ingredients: [],
  alternatives: [],
};
const multiple: TodayMealResponse = {
  status: "success",
  suggestions: [first, second, third],
  member_count: 2,
  water: {
    reference_period_days: 3,
    reference_required_ml: 18000,
    stock_available_ml: 12000,
    stock_known_ml: 12000,
    shortage_ml: 6000,
    calculation_status: "verified",
    message: "水があと6 L必要です。",
  },
};
const empty: TodayMealResponse = {
  status: "not_found",
  suggestions: [],
  member_count: 2,
  message: "条件に合う候補が見つかりませんでした。備蓄や家族の条件を見直してください。",
  water: {
    reference_period_days: 3,
    reference_required_ml: 18000,
    stock_available_ml: null,
    stock_known_ml: 6000,
    shortage_ml: null,
    calculation_status: "partial",
    message: "在庫の水の内容量を確認してください。",
  },
};
const errors = [
  "network",
  "UNAUTHORIZED",
  "AUTH_SERVICE_UNAVAILABLE",
  "FAMILY_NOT_CONFIGURED",
  "RECIPE_LIMIT_EXCEEDED",
  "RECIPE_SLOT_BUSY",
  "RECIPE_RESERVATION_EXPIRED",
  "AI_OUTPUT_INVALID",
  "AI_SERVICE_UNAVAILABLE",
] as const satisfies readonly TodayMealError[];
type Scenario = "single" | "multiple" | "empty" | "stale" | TodayMealError;

export class MockTodayMealError extends Error {
  constructor(readonly code: TodayMealError) {
    super(code);
  }
}

export async function loadMockTodayMeal(scenario: Scenario): Promise<TodayMealResponse> {
  await new Promise((resolve) => setTimeout(resolve, 150));
  switch (scenario) {
    case "multiple":
      return multiple;
    case "single":
      return { ...multiple, status: "success", suggestions: [first] };
    case "empty":
      return empty;
    case "stale":
      throw new MockTodayMealError("network");
    default:
      throw new MockTodayMealError(scenario);
  }
}

export function mockTodayPreview(value: string | undefined): {
  load: LoadTodayMeal;
  previous: TodayMealResponse | null;
} {
  const scenario =
    errors.find((code) => code === value) ??
    (value === "single" || value === "empty" || value === "stale" ? value : "multiple");
  return {
    load: () => loadMockTodayMeal(scenario),
    previous: scenario === "stale" ? multiple : null,
  };
}
