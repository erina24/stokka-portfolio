// 「作った」の確認ポップアップに出す中身を作る(画面を持たない計算だけ)。
// 画面設計 UI-010・API設計 §7-6:
// - 期限が近い物から並べる
// - 数で管理の在庫は 0 より下にしない。たりない分は「たりない数」として出す
// - 大袋は、使ったあとの残量を利用者が選ぶ(たっぷり/半分/少し/なくなった)
// - 量が計算できないときは 0 と見なさない

import { compareByExpiry } from "../stock/expiry";
import type { RemainingLevel, Stock } from "../stock/types";
import type { CookCompleteRequest, CookPreviewRow, CookStockUse } from "./types";

export function buildCookPreview(uses: CookStockUse[], stocks: Stock[]): CookPreviewRow[] {
  const byId = new Map(stocks.map((s) => [s.id, s]));
  return (
    [...uses]
      // 期限が近い順。期限なしは最後(在庫一覧・API と同じ)
      .sort((a, b) =>
        compareByExpiry(
          { id: a.stock_id ?? "", expires_on: a.expires_on },
          { id: b.stock_id ?? "", expires_on: b.expires_on },
        ),
      )
      .map((use) => {
        // 消された在庫(stock_id・stock_version が null)は「見つからない」にする(減らさない)
        const stock =
          use.stock_id === null || use.stock_version === null
            ? null
            : (byId.get(use.stock_id) ?? null);
        const kind = stock?.quantity_type === "bulk" ? "bulk" : "count";
        const empty = { before: null, after: null, shortage: null };
        if (!stock) return { use, stock, status: "missing", kind, ...empty };
        if (stock.version !== use.stock_version)
          return { use, stock, status: "changed", kind, ...empty };
        if (kind === "bulk") return { use, stock, status: "ok", kind, ...empty };
        if (
          use.calculation_status !== "verified" ||
          use.quantity === null ||
          stock.quantity === null
        ) {
          return { use, stock, status: "unknown", kind, ...empty };
        }
        const before = stock.quantity;
        const after = Math.max(before - use.quantity, 0);
        const shortage = Math.max(use.quantity - before, 0);
        return { use, stock, status: "ok", kind, before, after, shortage };
      })
  );
}

/** 大袋を使ったあとの残量の、はじめに選んでおく値(1つ下の段階) */
export function nextLowerLevel(level: RemainingLevel | null): RemainingLevel {
  if (level === "full") return "half";
  if (level === "half") return "low";
  return "empty";
}

/** API に送って減らす(残量を直す)行。見つからない・量がわからない行は送らない(#136 と同じ) */
export function rowsToUpdate(rows: CookPreviewRow[]): CookPreviewRow[] {
  return rows.filter((r) => r.status === "ok");
}

/**
 * 「減らす」(減らす在庫がないときは「作った」)を押せるか
 * - 提案のあとで変わった在庫(changed)が1つでもあれば押せない(API が 409 になる)
 * - 減らす在庫が1つもなくても押せる(「作った」の記録だけする。#138 で調理済みになる。ゆりさん #146 レビュー)
 * - 大袋は残量が選ばれていること
 */
export function canConfirm(
  rows: CookPreviewRow[],
  bulkLevels: Record<string, RemainingLevel | undefined>,
): boolean {
  const targets = rowsToUpdate(rows);
  return (
    rows.every((r) => r.status !== "changed") &&
    targets.every((r) => r.kind === "count" || !!bulkLevels[r.stock!.id])
  );
}

/**
 * POST /v1/recipes/{id}/complete で送る中身(更新する在庫すべての version を付ける)。
 * 量がわからない在庫・見つからない在庫は入れない(#136: 入れると 422)
 */
export function buildCompleteRequest(
  suggestionId: string,
  idempotencyKey: string,
  rows: CookPreviewRow[],
  bulkLevels: Record<string, RemainingLevel | undefined>,
): CookCompleteRequest {
  const targets = rowsToUpdate(rows);
  return {
    suggestion_id: suggestionId,
    idempotency_key: idempotencyKey,
    // ok の行は在庫が見つかっていて、version も同じ(stock の値を使う)
    expected_stock_versions: targets.map((r) => ({
      stock_id: r.stock!.id,
      version: r.stock!.version,
    })),
    bulk_remaining_updates: targets
      .filter((r) => r.kind === "bulk")
      .map((r) => ({
        stock_id: r.stock!.id,
        remaining_level:
          bulkLevels[r.stock!.id] ?? nextLowerLevel(r.stock?.remaining_level ?? null),
      })),
  };
}

/** 今回1回の「作った」のキー。ポップアップを開くたびに新しく作り、送り直しでは同じキーを使う */
export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return `cook-${crypto.randomUUID()}`;
  return `cook-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
