import { FALLBACK_OPTIONS, labelOf } from "./stock/options";

const ageGroupLabels = {
  adult: "大人",
  elementary: "小学生",
  preschool: "未就学児（3歳以上）",
} as const;
type AgeGroup = keyof typeof ageGroupLabels;
export type AgeGroupCounts = Record<AgeGroup, number>;
const ageGroups = Object.keys(ageGroupLabels) as AgeGroup[];

export function isAgeGroupCounts(value: unknown): value is AgeGroupCounts {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const counts = value as Partial<Record<AgeGroup, unknown>>;
  return ageGroups.every((group) => {
    const count = counts[group];
    return typeof count === "number" && Number.isSafeInteger(count) && count >= 0;
  });
}

export function formatMealAudience(counts: AgeGroupCounts): string {
  return ageGroups
    .filter((group) => counts[group] > 0)
    .map((group) => `${ageGroupLabels[group]}${counts[group]}人`)
    .join("・");
}

export type MealSuggestion = {
  suggestion_id: string;
  recipe_id: string;
  recipe_name: string;
  servings: number;
  age_group_counts: AgeGroupCounts;
  cooking_minutes: number;
  reason: string;
  nutrition_groups: ("staple" | "protein" | "vegetable")[];
  no_fire: boolean;
  no_cooking_water: boolean;
  stock_uses: {
    stock_id: string;
    stock_version: number;
    stock_name: string;
    expires_on: string | null;
    expiry_precision: "day" | "month" | null;
    quantity: number | null;
    unit_code: string | null;
    calculation_status: "verified" | "unknown";
  }[];
  additional_ingredients: { name: string; quantity_text: string | null }[];
  alternatives: {
    member_ids: string[];
    display_reason: string;
    recipe_id: string;
    recipe_name: string;
    servings: number;
    age_group_counts: AgeGroupCounts;
  }[];
};

export type MealWater = {
  reference_period_days: 3;
  reference_required_ml: number;
  stock_available_ml: number | null;
  stock_known_ml: number;
  shortage_ml: number | null;
  calculation_status: "verified" | "partial" | "unknown";
  message: string;
};

export type TodayMealResponse = {
  member_count: number;
  water: MealWater;
  message?: string;
} & (
  { status: "success"; suggestions: MealSuggestion[] } | { status: "not_found"; suggestions: [] }
);

const errorMessages = {
  network: "通信結果を確認できませんでした。もう一度探す場合は、通信状況を確認してください。",
  unknown: "ごはんの候補を取得できませんでした。時間をおいてお試しください。",
  timeout: "提案に時間がかかりすぎました。もう一度お試しください。",
  ACCOUNT_NOT_INITIALIZED: "家庭の初期設定が必要です。",
  STOCK_CONFLICT: "在庫や家族の条件が更新されました。内容を確認してから、もう一度お試しください。",
  UNAUTHORIZED: "ログインの状態を確認してください。",
  AUTH_SERVICE_UNAVAILABLE: "いまログインを確認できません。少し待ってからお試しください。",
  FAMILY_NOT_CONFIGURED: "ごはんの候補を見るには、家族の条件が必要です。",
  RECIPE_LIMIT_EXCEEDED: "今月の提案回数の上限に達しました。",
  RECIPE_SLOT_BUSY: "ほかの提案を処理しています。少し待ってからお試しください。",
  RECIPE_RESERVATION_EXPIRED: "提案の処理期限が切れました。",
  AI_OUTPUT_INVALID: "提案を表示できませんでした。時間をおいてお試しください。",
  AI_SERVICE_UNAVAILABLE: "いま提案サービスを利用できません。少し待ってからお試しください。",
};

export type TodayMealError = keyof typeof errorMessages;

export type LoadTodayMeal = () => Promise<TodayMealResponse>;

export function todayErrorMessage(code: TodayMealError): string {
  return errorMessages[code];
}

export function nextCandidate(index: number, count: number): number {
  return count > 1 ? (index + 1) % count : 0;
}

export function waterAmount(ml: number | null): string {
  return ml === null
    ? "要確認"
    : `${new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 6 }).format(ml / 1000)} L`;
}

export function stockAmount(quantity: number | null, unitCode: string | null): string {
  if (quantity === null) return "量を確認してください";
  const unit = labelOf(FALLBACK_OPTIONS.units, unitCode);
  return unit ? `${quantity}${unit}` : `${quantity}（単位要確認）`;
}
