import { ApiError, apiFetch } from "../apiClient";
import { compareByExpiry } from "./expiry";
import { FALLBACK_OPTIONS } from "./options";
import type { Stock, StockCreate, StockOptions, StockPatch } from "./types";

// 在庫APIの呼び出し口。画面はここの関数だけを使う。
//
// NEXT_PUBLIC_STOCK_API で切り替える:
// - "mock"(既定): ブラウザの localStorage に保存する。API がなくても画面を動かせる
//   (再読み込みしても残る。ほかのブラウザ・PC とは共有されない)
// - "api": FastAPI の /v1/stocks を呼ぶ(API設計 §3)
//   呼び方・ログインのトークン・エラーの読み方は、ログイン(PR #57)の lib/apiClient.ts を使う

export { ApiError };

export type StockApi = {
  listStocks(): Promise<Stock[]>;
  createStock(input: StockCreate): Promise<Stock>;
  getStockOptions(): Promise<StockOptions>;
  // 修正画面(一覧の行を押して開く)で使う
  getStock(id: string): Promise<Stock>;
  updateStock(id: string, input: StockPatch): Promise<Stock>;
  deleteStock(id: string): Promise<void>;
};

// ---- 期限が近い順(同じ期限なら先に登録した順)。期限なしは最後(API と同じ) ----
export function sortByExpiry(items: Stock[]): Stock[] {
  return [...items].sort(compareByExpiry);
}

// ---- API につなぐ版 ----

// 家庭がまだ作られていないとき(404 ACCOUNT_NOT_INITIALIZED)は、
// POST /v1/me/bootstrap で作ってから、もう一度だけ呼ぶ(API設計 §1-2。何度呼んでも家庭は増えない)。
// ふつうはログインのあとに作られているので、念のため。
async function withAccount<T>(call: () => Promise<T>): Promise<T> {
  try {
    return await call();
  } catch (e) {
    if (!(e instanceof ApiError && e.code === "ACCOUNT_NOT_INITIALIZED")) throw e;
    await apiFetch("/v1/me/bootstrap", { method: "POST" });
    return call();
  }
}

export const httpStockApi: StockApi = {
  async listStocks() {
    const res = await withAccount(() => apiFetch<{ items: Stock[] }>("/v1/stocks"));
    return res.body.items; // 並び順は API が期限の近い順で返す
  },
  async createStock(input) {
    const res = await withAccount(() =>
      apiFetch<Stock>("/v1/stocks", { method: "POST", body: JSON.stringify(input) }),
    );
    return res.body;
  },
  async getStockOptions() {
    return (await apiFetch<StockOptions>("/v1/stock-options")).body;
  },
  async getStock(id) {
    const res = await withAccount(() => apiFetch<Stock>(`/v1/stocks/${encodeURIComponent(id)}`));
    return res.body;
  },
  async updateStock(id, input) {
    const res = await withAccount(() =>
      apiFetch<Stock>(`/v1/stocks/${encodeURIComponent(id)}`, {
        method: "PATCH",
        body: JSON.stringify(input),
      }),
    );
    return res.body;
  },
  async deleteStock(id) {
    await withAccount(() =>
      apiFetch<null>(`/v1/stocks/${encodeURIComponent(id)}`, { method: "DELETE" }),
    );
  },
};

// ---- モック版(localStorage) ----
const MOCK_KEY = "rolling-stock:mock-stocks:v1";

function readMock(): Stock[] {
  try {
    const raw = window.localStorage.getItem(MOCK_KEY);
    return raw ? (JSON.parse(raw) as Stock[]) : [];
  } catch {
    return [];
  }
}

// 「作った」のモック(lib/cook/api.ts)も、同じお試しデータを読み書きする
export const readMockStocks = readMock;
export function writeMockStocks(items: Stock[]) {
  window.localStorage.setItem(MOCK_KEY, JSON.stringify(items));
}

function wait(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export const mockStockApi: StockApi = {
  async listStocks() {
    await wait(200);
    return sortByExpiry(readMock());
  },
  async createStock(input) {
    await wait(200);
    if (input.expires_on === null || input.expiry_precision === null) {
      throw new ApiError(422, "VALIDATION_ERROR", "お試しデータには期限を入力してください。");
    }
    const items = readMock();
    const nextId = items.reduce((max, s) => Math.max(max, Number(s.id)), 0) + 1;
    // API の 201 と同じく、使わない項目も null で入れて返す
    const stock: Stock = {
      quantity: null,
      unit_code: null,
      remaining_level: null,
      ...input,
      expires_on: input.expires_on,
      expiry_precision: input.expiry_precision,
      id: String(nextId),
      version: 1,
    };
    window.localStorage.setItem(MOCK_KEY, JSON.stringify([...items, stock]));
    return stock;
  },
  async getStockOptions() {
    return FALLBACK_OPTIONS;
  },
  async getStock(id) {
    await wait(200);
    const found = readMock().find((s) => s.id === id);
    if (!found) throw new ApiError(404, "RESOURCE_NOT_FOUND", "見つかりません");
    return found;
  },
  async updateStock(id, input) {
    await wait(200);
    const items = readMock();
    const current = items.find((s) => s.id === id);
    if (!current) throw new ApiError(404, "RESOURCE_NOT_FOUND", "見つかりません");
    // API と同じく、開いたあとで変わっていたら 409
    if (current.version !== input.expected_version) {
      throw new ApiError(
        409,
        "STOCK_CONFLICT",
        "在庫が更新されています。再取得して確認してください",
      );
    }
    const { expected_version: _version, ...changes } = input;
    // 数で管理 ⇔ 大袋を切りかえたときは、使わない項目を null にする(API と同じ)
    const stock: Stock = {
      ...current,
      quantity: null,
      unit_code: null,
      remaining_level: null,
      ...changes,
      id,
      version: current.version + 1,
    };
    writeMockStocks(items.map((s) => (s.id === id ? stock : s)));
    return stock;
  },
  async deleteStock(id) {
    await wait(200);
    writeMockStocks(readMock().filter((s) => s.id !== id));
  },
};

export const STOCK_API_MODE = process.env.NEXT_PUBLIC_STOCK_API === "api" ? "api" : "mock";
export const stockApi: StockApi = STOCK_API_MODE === "api" ? httpStockApi : mockStockApi;
