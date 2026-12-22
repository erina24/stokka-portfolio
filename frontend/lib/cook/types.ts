// 「作った」(UI-010 → 在庫を減らす)の型。
// API設計 §7-5(提案つきのレシピ詳細の stock_uses)と §7-6(POST /v1/recipes/{id}/complete)に合わせています。
// ID はAPIでは数字の文字列です(数値として扱わない)。

import type { ExpiryPrecision, RemainingLevel, Stock } from "../stock/types";

/** その1食で使う在庫(提案したときの写し)。API設計 §7-3・§7-5 の stock_uses */
export type CookStockUse = {
  // 提案のあとで在庫が消されたときは null(#120。名前・期限は提案したときの写しが残る)
  stock_id: string | null;
  stock_version: number | null;
  stock_name: string;
  // 期限なしの在庫は null(API設計 §7-5「NULL期限も保持」)
  expires_on: string | null; // YYYY-MM-DD
  expiry_precision: ExpiryPrecision | null;
  quantity: number | null; // 数で管理の在庫で使う数。大袋・計算できないときは null
  unit_code: string | null;
  calculation_status: "verified" | "unknown";
};

/**
 * ポップアップの1行(減らす在庫1つ分)
 * - ok: 減らせる
 * - missing: 在庫が見つからない(提案のあとで消された)→ 減らさない(API も対象にしない)
 * - changed: 提案のあとで在庫が変わった(version がちがう)→ API は 409 になるので「減らす」を押せない
 * - unknown: 使う量が計算できない(0 と見なさない)→ 減らさない(API は CALCULATION_UNKNOWN で返す。#136)
 */
export type CookRowStatus = "ok" | "missing" | "changed" | "unknown";

export type CookPreviewRow = {
  use: CookStockUse;
  stock: Stock | null; // いまの在庫
  status: CookRowStatus;
  kind: "count" | "bulk";
  // 数で管理のときだけ入る(大袋・ok 以外は null)
  before: number | null;
  after: number | null;
  shortage: number | null; // たりない数(0 なら足りている)
};

/** POST /v1/recipes/{id}/complete で送る形(API設計 §7-6) */
export type CookCompleteRequest = {
  suggestion_id: string;
  idempotency_key: string;
  expected_stock_versions: { stock_id: string; version: number }[];
  bulk_remaining_updates: { stock_id: string; remaining_level: RemainingLevel }[];
};

/** 在庫がたりなかった分(API設計 §7-6「在庫不足時に必要な応答項目」) */
export type CookShortage = {
  stock_id: string;
  requested_quantity: number | null;
  actually_deducted_quantity: number | null;
  shortage_quantity: number | null; // 計算できないときは null(0 と見なさない)
  unit_code: string | null;
  reason_code: "INSUFFICIENT_STOCK" | "CALCULATION_UNKNOWN" | string;
};

/** 200 の形(はじめての成功も、同じキーの送り直しも同じ) */
export type CookCompleteResponse = {
  completion_id: string;
  status: "completed";
  suggestion_id: string;
  updated_stocks: {
    stock_id: string;
    version: number;
    quantity?: number;
    unit_code?: string | null;
    remaining_level?: RemainingLevel;
  }[];
  shortages: CookShortage[];
};
