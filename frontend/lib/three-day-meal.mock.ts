import {
  mealDays,
  mealTimes,
  ThreeDayError,
  type MealMode,
  type PlannedMeal,
  type ThreeDayPlan,
} from "./three-day-meal";

const menus = {
  normal: [
    "おかゆ",
    "ツナごはん",
    "きなこパン",
    "サバごはん",
    "カレー",
    "豆のサラダ",
    "カレースープ",
    "パスタ",
    "スープごはん",
  ],
  no_fire: [
    "そのままパン",
    "シリアル",
    "クラッカー",
    "ツナサラダ",
    "豆のサラダ",
    "缶詰サンド",
    "そのままごはん",
    "ツナ豆サラダ",
    "冷製スープ",
  ],
  no_cooking_water: [
    "ジャムパン",
    "サバの缶詰",
    "乾パン",
    "ツナサンド",
    "レトルトカレー",
    "豆のサラダ",
    "きなこパン",
    "温めたパックごはん",
    "コーンのサラダ",
  ],
};
const slots = mealDays.flatMap((day) =>
  (Object.keys(mealTimes) as PlannedMeal["meal"][]).map((meal) => ({ day, meal })),
);
function fixture(mode: MealMode, scenario?: string): ThreeDayPlan {
  const infantOnly = scenario === "infant-only";
  const empty = scenario === "empty" || infantOnly;
  const hasInfant = infantOnly || scenario === "baby-empty" || scenario === "baby-stock";
  const audiences = scenario === "audiences";
  const memberCount = infantOnly ? 1 : audiences ? 4 : hasInfant ? 3 : 2;
  const partial = scenario === "partial";
  const unknown = partial || scenario === "unknown";
  const planned = empty ? 0 : partial ? 7 : 9;
  const cooking = empty || mode === "no_cooking_water" ? 0 : 350;
  const planIndex = Object.keys(menus).indexOf(mode);
  return {
    status: empty ? "not_found" : partial ? "partial" : "success",
    plan_id: String(700 + planIndex),
    mode,
    requested_meals: 9,
    planned_meals: planned,
    member_count: memberCount,
    meals: slots.slice(0, planned).map((slot, index) => ({
      ...slot,
      recipe_id: String(100 + planIndex * 9 + index),
      suggestion_id: String(800 + planIndex * 9 + index),
      recipe_name: menus[mode][index],
      servings: audiences && index > 0 ? 3.6 : 1.8,
      age_group_counts:
        audiences && index > 0
          ? { adult: 2, elementary: 1, preschool: 1 }
          : { adult: 1, elementary: 1, preschool: 0 },
      alternatives:
        audiences && index === 0
          ? [
              {
                member_ids: ["3"],
                display_reason: "魚が苦手な人向け",
                recipe_id: "901",
                recipe_name: "豆のごはん",
                servings: 1,
                age_group_counts: { adult: 1, elementary: 0, preschool: 0 },
              },
              {
                member_ids: ["4"],
                display_reason: "豆が苦手な人向け",
                recipe_id: "902",
                recipe_name: "コーンのおかゆ",
                servings: 0.8,
                age_group_counts: { adult: 0, elementary: 0, preschool: 1 },
              },
            ]
          : [],
      nutrition_groups: [],
      no_fire: mode === "no_fire",
      no_cooking_water: mode === "no_cooking_water",
      cooking_water_ml: index === 0 ? cooking : 0,
    })),
    unfilled_slots: slots.slice(planned).map((slot, index) => ({
      ...slot,
      reason_code: empty
        ? "NO_SELECTION"
        : index === 0
          ? "INSUFFICIENT_STOCK"
          : "INSUFFICIENT_RECIPES",
    })),
    stock_usage_totals: empty
      ? []
      : [
          {
            stock_id: "101",
            stock_name: "サバ水煮缶",
            expires_on: "2027-07-31",
            quantity: 2,
            unit_code: "can",
            calculation_status: "verified",
          },
        ],
    shortages: unknown
      ? [
          {
            kind: "stock",
            stock_id: "102",
            stock_name: "パックごはん",
            expires_on: null,
            missing_quantity: null,
            unit_code: "piece",
            calculation_status: "unknown",
            message: "手元の量を確認してください。",
          },
        ]
      : [],
    water: {
      reference_period_days: 3,
      reference_required_ml: memberCount * 9000,
      stock_available_ml: unknown ? null : 12000,
      stock_known_ml: unknown ? 6000 : 12000,
      shortage_ml: unknown ? null : Math.max(0, memberCount * 9000 - 12000),
      cooking_required_ml: unknown && cooking > 0 ? null : cooking,
      cooking_known_ml: cooking,
      calculation_status: unknown ? "partial" : "verified",
      message: unknown
        ? "ストックの内容量を確認してください。"
        : infantOnly
          ? "表示例では水は足りています。"
          : "表示例では水が不足しています。",
    },
    baby_stocks:
      scenario === "baby-empty" || infantOnly
        ? []
        : scenario === "baby-stock"
          ? [{ subcategory_code: "baby_food", quantity: 3, unit_code: "meal" }]
          : null,
  };
}
const errors = {
  network: "network",
  stale: "network",
  unauthorized: "UNAUTHORIZED",
  family: "FAMILY_NOT_CONFIGURED",
  limit: "RECIPE_LIMIT_EXCEEDED",
  busy: "RECIPE_SLOT_BUSY",
  expired: "RECIPE_RESERVATION_EXPIRED",
  invalid: "AI_OUTPUT_INVALID",
  unavailable: "AI_SERVICE_UNAVAILABLE",
  auth: "AUTH_SERVICE_UNAVAILABLE",
} as const;

export function mockThreeDayPreview(scenario?: string) {
  return {
    previous: scenario === "stale" ? fixture("normal", "partial") : undefined,
    async load(mode: MealMode) {
      await new Promise((resolve) => setTimeout(resolve, scenario === "loading" ? 4500 : 150));
      if (scenario && Object.hasOwn(errors, scenario)) {
        throw new ThreeDayError(errors[scenario as keyof typeof errors]);
      }
      return fixture(mode, scenario);
    },
  };
}
