import {
  ShoppingError,
  type ShoppingDays,
  type ShoppingErrorCode,
  type ShoppingList,
} from "./shopping-list";

const groupRows = [
  ["water", "水", "ml", 18000, 12000, 6000, 42000, 30000],
  ["staple", "主食", "meal", 17, 12, 5, 38, 26],
  ["main_dish", "主菜", "meal", 17, 10, 7, 38, 28],
  ["side_dish", "副菜", "meal", 11, 11, 0, 26, 15],
  ["ready_to_eat", "そのまま食べられる物", "times", 6, 2, 4, 13, 11],
] as const;

function fixture(days: ShoppingDays, scenario?: string, calculatedAt?: string): ShoppingList {
  const base = {
    days,
    member_count: 2,
    total_portion: 1.8,
    can_recalculate: scenario !== "read-only",
  };
  if (scenario === "not-created" && !calculatedAt) {
    return {
      ...base,
      status: "not_created",
      shopping_list_id: null,
      calculated_at: null,
      items: [],
      unclassified_stocks: [],
    };
  }

  const enough = scenario === "enough" || scenario === "classification";
  const unknown = scenario === "unknown" || scenario === "both";
  return {
    ...base,
    status: "saved",
    shopping_list_id: days === 3 ? "801" : "802",
    calculated_at: calculatedAt ?? "2026-12-05T10:00:00+09:00",
    items: groupRows.map(
      ([code, name, unit, required3, stock, shortage3, required7, shortage7]) => {
        const required = days === 3 ? required3 : required7;
        const missing = unknown && code === "staple";
        return {
          stockpile_group_code: code,
          stockpile_group_name: name,
          amount_unit: unit,
          required_amount: required,
          stock_amount: missing ? null : enough ? required : stock,
          shortage_amount: missing ? null : enough ? 0 : days === 3 ? shortage3 : shortage7,
          stock_unknown_reasons: missing
            ? ["bulk_remaining", "no_content_amount", "unit_mismatch"]
            : [],
        };
      },
    ),
    unclassified_stocks:
      scenario === "classification" || scenario === "both"
        ? [{ stock_id: "101", stock_name: "分類を確認する備蓄品" }]
        : [],
  };
}

const errors: ReadonlyMap<string, ShoppingErrorCode> = new Map([
  ["network", "network"],
  ["stale", "network"],
  ["unauthorized", "UNAUTHORIZED"],
  ["account", "ACCOUNT_NOT_INITIALIZED"],
  ["family", "FAMILY_NOT_CONFIGURED"],
  ["invalid", "VALIDATION_ERROR"],
  ["internal", "INTERNAL_SERVER_ERROR"],
  ["auth", "AUTH_SERVICE_UNAVAILABLE"],
]);

export function mockShoppingList(scenario?: string) {
  const saved = new Map<ShoppingDays, ShoppingList>();
  async function wait() {
    await new Promise((resolve) => setTimeout(resolve, scenario === "loading" ? 4500 : 160));
    const error = scenario && errors.get(scenario);
    if (error) throw new ShoppingError(error);
  }

  return {
    previous: scenario === "stale" ? fixture(3) : undefined,
    async get(days: ShoppingDays) {
      await wait();
      return saved.get(days) ?? fixture(days, scenario);
    },
    async calculate(days: ShoppingDays) {
      await wait();
      if (scenario === "read-only" || scenario === "paid") {
        throw new ShoppingError("PAID_FEATURE_REQUIRED");
      }
      if (scenario === "calculate-error") throw new ShoppingError("network");
      const result = fixture(days, scenario, new Date().toISOString());
      saved.set(days, result);
      return result;
    },
  };
}
