import assert from "node:assert/strict";
import test from "node:test";
import {
  compareByExpiry,
  countExpiryAlerts,
  expiryBadge,
  formatExpiry,
  isUsedUp,
} from "../lib/stock/expiry";
import type { Stock } from "../lib/stock/types";

const TODAY = "2026-12-04";

function stock(id: string, over: Partial<Stock> = {}): Stock {
  return {
    id,
    version: 1,
    name: `在庫${id}`,
    quantity_type: "count",
    quantity: 1,
    unit_code: "piece",
    remaining_level: null,
    content_amount: null,
    content_unit: null,
    expires_on: "2027-06-30",
    expiry_precision: "day",
    expiry_type: "best_before",
    category_major_code: "staple",
    category_major_custom: null,
    category_minor_code: null,
    storage_location_code: null,
    ...over,
  };
}

const NO_EXPIRY = { expires_on: null, expiry_precision: null, expiry_type: null } as const;

test("期限なしはバッジなし、表示は「期限なし」", () => {
  assert.equal(expiryBadge(null, TODAY), null);
  assert.equal(formatExpiry(null, null), "期限なし");
});

test("期限があるときのバッジと表示は今までどおり", () => {
  assert.equal(expiryBadge("2026-12-03", TODAY), "expired");
  assert.equal(expiryBadge(TODAY, TODAY), "soon");
  assert.equal(expiryBadge("2027-01-04", TODAY), "soon");
  assert.equal(expiryBadge("2027-01-05", TODAY), null);
  assert.equal(formatExpiry("2027-07-15", "day"), "2027年7月15日");
  assert.equal(formatExpiry("2027-07-31", "month"), "2027年7月");
});

test("数量0・なくなったを見分ける", () => {
  assert.equal(isUsedUp(stock("1", { quantity: 0 })), true);
  assert.equal(isUsedUp(stock("2", { quantity: 3 })), false);
  const bulk = { quantity_type: "bulk", quantity: null, unit_code: null } as const;
  assert.equal(isUsedUp(stock("3", { ...bulk, remaining_level: "empty" })), true);
  assert.equal(isUsedUp(stock("4", { ...bulk, remaining_level: "low" })), false);
});

test("期限切れ・期限が近い数に、期限なしと数量0は入れない", () => {
  const items = [
    stock("1", { expires_on: "2026-11-30" }), // 期限切れ
    stock("2", { expires_on: "2026-12-20" }), // 近い
    stock("3", { expires_on: "2026-12-10", quantity: 0 }), // 近いが数量0
    stock("4", { expires_on: "2026-11-01", quantity: 0 }), // 期限切れだが数量0
    stock("5", { quantity: 0, ...NO_EXPIRY }), // 期限なし
    stock("6", {
      quantity_type: "bulk",
      quantity: null,
      unit_code: null,
      remaining_level: "empty",
      expires_on: "2026-12-05",
    }), // 近いが大袋なくなった
    stock("7", {
      quantity_type: "bulk",
      quantity: null,
      unit_code: null,
      remaining_level: "half",
      expires_on: "2026-12-05",
    }), // 近い(大袋)
    stock("8"), // 先の期限
  ];
  assert.deepEqual(countExpiryAlerts(items, TODAY), { expired: 1, soon: 2 });
  assert.deepEqual(countExpiryAlerts([], TODAY), { expired: 0, soon: 0 });
});

test("並び順: 期限が近い順、期限なしは最後(同じなら id 順)", () => {
  const items = [
    stock("5", NO_EXPIRY),
    stock("2", { expires_on: "2027-01-01" }),
    stock("3", NO_EXPIRY),
    stock("4", { expires_on: "2026-12-10" }),
    stock("1", { expires_on: "2027-01-01" }),
  ];
  assert.deepEqual(
    [...items].sort(compareByExpiry).map((s) => s.id),
    ["4", "1", "2", "3", "5"],
  );
});
