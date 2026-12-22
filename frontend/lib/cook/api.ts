import { ApiError, apiFetch } from "../apiClient";
import { STOCK_API_MODE, readMockStocks, writeMockStocks } from "../stock/api";
import type {
  CookCompleteRequest,
  CookCompleteResponse,
  CookShortage,
  CookStockUse,
} from "./types";

// 「作った」の呼び出し口。画面はここの関数だけを使う。
// 切り替えは在庫と同じ NEXT_PUBLIC_STOCK_API("mock" が既定 / "api")。
// - api: POST /v1/recipes/{id}/complete(API設計 §7-6、ゆりさん担当の API ができたらつながる)
// - mock: 在庫のお試しデータ(localStorage)を API と同じ決まりで減らす

export { ApiError };

export type CookApi = {
  /**
   * uses はモックだけが使う(本物の API は suggestion_id から、サーバーが持っている割り当てを使う)
   */
  completeCooking(
    recipeId: string,
    request: CookCompleteRequest,
    uses: CookStockUse[],
  ): Promise<CookCompleteResponse>;
};

export const httpCookApi: CookApi = {
  async completeCooking(recipeId, request) {
    const res = await apiFetch<CookCompleteResponse>(
      `/v1/recipes/${encodeURIComponent(recipeId)}/complete`,
      { method: "POST", body: JSON.stringify(request) },
    );
    return res.body;
  },
};

// ---- モック版 ----
const DONE_KEY = "rolling-stock:mock-cook-done:v1"; // 冪等キー → はじめの結果

type Done = Record<string, { body: string; result: CookCompleteResponse }>;

function readDone(): Done {
  try {
    return JSON.parse(window.localStorage.getItem(DONE_KEY) ?? "{}") as Done;
  } catch {
    return {};
  }
}

export const mockCookApi: CookApi = {
  async completeCooking(_recipeId, request, uses) {
    await new Promise((r) => setTimeout(r, 300));
    const body = JSON.stringify(request);
    const done = readDone();
    const prev = done[request.idempotency_key];
    // 同じキー+同じ中身 → はじめの結果を返す / 中身がちがう → 409(API設計 §7-6)
    if (prev) {
      if (prev.body === body) return prev.result;
      throw new ApiError(409, "IDEMPOTENCY_CONFLICT", "同じ操作を別の内容で送りました");
    }
    // 同じ1食を、ちがうキーでもう一度「作った」→ 409(#138 と同じ。もう一度作るときは新しく提案する)
    if (Object.values(done).some((d) => d.result.suggestion_id === request.suggestion_id)) {
      throw new ApiError(409, "SUGGESTION_ALREADY_COOKED", "この食事は調理済みです");
    }
    return completeOnMock(request, uses, done, body);
  },
};

function completeOnMock(
  request: CookCompleteRequest,
  uses: CookStockUse[],
  done: Done,
  body: string,
): CookCompleteResponse {
  const stocks = readMockStocks();
  const byId = new Map(stocks.map((s) => [s.id, s]));
  // version がひとつでもちがえば、何も減らさずに 409(途中だけ減った状態を作らない)
  for (const v of request.expected_stock_versions) {
    if (byId.get(v.stock_id)?.version !== v.version) {
      throw new ApiError(409, "STOCK_CONFLICT", "在庫が変わりました");
    }
  }
  const levels = new Map(
    request.bulk_remaining_updates.map((b) => [b.stock_id, b.remaining_level]),
  );
  const updated: CookCompleteResponse["updated_stocks"] = [];
  const shortages: CookShortage[] = [];
  for (const use of uses) {
    const s = use.stock_id === null ? undefined : byId.get(use.stock_id);
    if (!s) continue; // 消された在庫は減らさない
    if (s.quantity_type === "bulk") {
      s.remaining_level = levels.get(s.id) ?? s.remaining_level;
      s.version += 1;
      updated.push({
        stock_id: s.id,
        version: s.version,
        remaining_level: s.remaining_level ?? undefined,
      });
      continue;
    }
    // 使う量がわからないときは減らさない(0 と見なさない。API の CALCULATION_UNKNOWN と同じ)
    if (use.calculation_status !== "verified" || use.quantity === null) {
      shortages.push({
        stock_id: s.id,
        requested_quantity: null,
        actually_deducted_quantity: null,
        shortage_quantity: null,
        unit_code: s.unit_code,
        reason_code: "CALCULATION_UNKNOWN",
      });
      continue;
    }
    const before = s.quantity ?? 0;
    const want = use.quantity;
    const used = Math.min(before, want);
    s.quantity = before - used; // 0 より下にしない
    s.version += 1;
    updated.push({
      stock_id: s.id,
      version: s.version,
      quantity: s.quantity,
      unit_code: s.unit_code,
    });
    if (want > before) {
      shortages.push({
        stock_id: s.id,
        requested_quantity: want,
        actually_deducted_quantity: used,
        shortage_quantity: want - before,
        unit_code: s.unit_code,
        reason_code: "INSUFFICIENT_STOCK",
      });
    }
  }
  writeMockStocks(stocks);
  const result: CookCompleteResponse = {
    completion_id: String(Object.keys(done).length + 1),
    status: "completed",
    suggestion_id: request.suggestion_id,
    updated_stocks: updated,
    shortages,
  };
  window.localStorage.setItem(
    DONE_KEY,
    JSON.stringify({ ...done, [request.idempotency_key]: { body, result } }),
  );
  return result;
}

export const cookApi: CookApi = STOCK_API_MODE === "api" ? httpCookApi : mockCookApi;
