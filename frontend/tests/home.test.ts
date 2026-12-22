// ホームの「期限が近い備蓄」を選ぶ関数を確かめる(lib/stock/home.ts)
// 動かし方:tsc で commonjs に直してから node --test で動かす(tests/run-stock-expiry-tests.cjs と同じやり方)
import assert from "node:assert/strict";
import test from "node:test";
import { nearExpiryStocks } from "../lib/stock/home";
import type { Stock } from "../lib/stock/types";

const TODAY = "2026-12-10";

// テスト用の在庫(使う項目だけ変える)
function stock(id: string, expiresOn: string | null, quantity = 1): Stock {
  return {
    id,
    version: 1,
    name: `在庫${id}`,
    quantity_type: "count",
    quantity,
    unit_code: "piece",
    remaining_level: null,
    content_amount: null,
    content_unit: null,
    expires_on: expiresOn,
    expiry_precision: expiresOn ? "day" : null,
    expiry_type: expiresOn ? "best_before" : null,
    category_major_code: "staple",
    category_major_custom: null,
    category_minor_code: null,
    storage_location_code: null,
  };
}

test("期限が近い順に、3件だけ出す", () => {
  const items = [
    stock("1", "2027-03-01"),
    stock("2", "2026-12-20"),
    stock("3", "2026-12-10"),
    stock("4", "2027-01-15"),
  ];
  const { shown, rest } = nearExpiryStocks(items, TODAY);
  assert.deepEqual(
    shown.map((item) => item.id),
    ["3", "2", "4"],
  );
  assert.equal(rest, 1); // 4件目は出さず「ほか1件」
});

test("0個・期限なし・期限が切れた在庫は出さない", () => {
  const items = [
    stock("1", "2026-12-09"), // 期限切れ(きのうまで)
    stock("2", null, 0), // 期限なし(数量0)
    stock("3", "2026-12-15", 0), // 0個
    stock("4", "2026-12-31"),
  ];
  const { shown, rest } = nearExpiryStocks(items, TODAY);
  assert.deepEqual(
    shown.map((item) => item.id),
    ["4"],
  );
  assert.equal(rest, 0); // 出さない在庫は「ほか〇件」にも数えない
});
