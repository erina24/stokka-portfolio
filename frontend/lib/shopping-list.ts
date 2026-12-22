export type ShoppingDays = 3 | 7;
export type AmountUnit = "ml" | "meal" | "times";

type ShoppingItem = {
  stockpile_group_code: string;
  stockpile_group_name: string;
  amount_unit: AmountUnit;
  required_amount: number;
  stock_amount: number | null;
  shortage_amount: number | null;
  stock_unknown_reasons: string[];
};

export type ShoppingList = {
  days: ShoppingDays;
  member_count: number;
  total_portion: number;
  can_recalculate: boolean;
} & (
  | {
      status: "saved";
      shopping_list_id: string;
      calculated_at: string;
      items: ShoppingItem[];
      unclassified_stocks: { stock_id: string; stock_name: string }[];
    }
  | {
      status: "not_created";
      shopping_list_id: null;
      calculated_at: null;
      items: [];
      unclassified_stocks: [];
    }
);

export type ShoppingListSource = {
  get: (days: ShoppingDays) => Promise<ShoppingList>;
  calculate: (days: ShoppingDays) => Promise<ShoppingList>;
};
export type ShoppingAction = "get" | "calculate";

const errorMessages = {
  network: "通信を確認してから、もう一度お試しください。",
  UNAUTHORIZED: "ログインの状態を確認してください。",
  ACCOUNT_NOT_INITIALIZED: "家庭情報を準備できていません。ログインの状態を確認してください。",
  VALIDATION_ERROR: "対象日数を確認してください。",
  INTERNAL_SERVER_ERROR: "うまくいきませんでした。時間をおいて、もう一度お試しください。",
  AUTH_SERVICE_UNAVAILABLE: "ログインを確認できません。少し待ってからお試しください。",
  PAID_FEATURE_REQUIRED:
    "リストの更新は、お試し期間中か、有料プランで使えます。前に作ったリストは見られます。",
  FAMILY_NOT_CONFIGURED: "備蓄の目安を表示するには、家族情報の入力が必要です。",
};

export type ShoppingErrorCode = keyof typeof errorMessages;
export class ShoppingError extends Error {
  constructor(readonly code: ShoppingErrorCode) {
    super(code);
  }
}

export function shoppingErrorMessage(code: ShoppingErrorCode) {
  return errorMessages[code];
}

export async function requestShoppingList(
  source: ShoppingListSource,
  days: ShoppingDays,
  action: ShoppingAction,
  previous?: ShoppingList,
): Promise<{ result?: ShoppingList; error?: ShoppingErrorCode }> {
  const retained = previous?.days === days ? previous : undefined;
  try {
    if (action === "calculate" && !retained?.can_recalculate) {
      throw new ShoppingError("PAID_FEATURE_REQUIRED");
    }
    const result = await source[action](days);
    if (result?.days !== days || (action === "calculate" && result.status !== "saved")) {
      throw new ShoppingError("INTERNAL_SERVER_ERROR");
    }
    return { result, error: undefined };
  } catch (error) {
    const code = error instanceof ShoppingError ? error.code : "network";
    return {
      result:
        retained?.can_recalculate && code === "PAID_FEATURE_REQUIRED"
          ? { ...retained, can_recalculate: false }
          : retained,
      error: code,
    };
  }
}

export function summarizeShoppingList(result: ShoppingList) {
  if (result.status === "not_created") return "not_created";
  if (
    result.unclassified_stocks.length ||
    result.items.some(
      (item) =>
        item.stock_amount === null ||
        item.shortage_amount === null ||
        item.stock_unknown_reasons.length,
    )
  )
    return "check";
  if (!result.items.length) return "empty";
  return result.items.every((item) => item.shortage_amount === 0) ? "enough" : "short";
}

const number = new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 3 });
export function formatAmount(value: number | null, unit: AmountUnit, unknown: string) {
  if (value === null) return unknown;
  if (unit === "ml") {
    // Split the safe integer before formatting to preserve every milliliter.
    const remainder = value % 1000;
    const fraction = String(remainder).padStart(3, "0").replace(/0+$/, "");
    const liters = number.format((value - remainder) / 1000);
    return `${liters}${fraction ? `.${fraction}` : ""} L`;
  }
  return `${number.format(value)}${unit === "meal" ? "食" : "回"}`;
}

const reasons: ReadonlyMap<string, string> = new Map([
  ["bulk_remaining", "大袋の残量を換算できません。"],
  ["no_content_amount", "内容量が未登録です。"],
  ["unit_mismatch", "単位が一致せず、換算できません。"],
]);

export function stockUnknownReason(code: string) {
  return reasons.get(code) ?? "在庫の量や単位を確認してください。";
}
