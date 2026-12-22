import assert from "node:assert/strict";
import test from "node:test";
import { addTag, collectTags, filterByTag, normalizeTag, withTags } from "../lib/stock/tags";
import type { Stock, StockCreate } from "../lib/stock/types";

function stock(id: string, tags?: string[]): Stock {
  return {
    id,
    version: 1,
    name: `在庫${id}`,
    quantity_type: "count",
    quantity: 1,
    unit_code: "can",
    remaining_level: null,
    content_amount: null,
    content_unit: null,
    expires_on: "2027-01-31",
    expiry_precision: "day",
    expiry_type: "best_before",
    category_major_code: "fish",
    category_major_custom: null,
    category_minor_code: null,
    storage_location_code: null,
    ...(tags ? { tags } : {}),
  };
}

test("タグは API と同じに直す(前後の空白・先頭の # を1つ外す)", () => {
  assert.deepEqual(normalizeTag(" #キャンプ "), { ok: true, name: "キャンプ" });
  assert.deepEqual(normalizeTag("＃ 体調不良"), { ok: true, name: "体調不良" });
  assert.deepEqual(normalizeTag("あ".repeat(20)), { ok: true, name: "あ".repeat(20) });
  for (const raw of ["", " # ", "##二重", "あ".repeat(21), "改\n行"]) {
    assert.equal(normalizeTag(raw).ok, false, raw);
  }
});

test("同じタグは足さない・1つの備蓄に5つまで", () => {
  assert.deepEqual(addTag(["キャンプ"], "#キャンプ"), { tags: ["キャンプ"] });
  const five = ["a", "b", "c", "d", "e"];
  assert.deepEqual(addTag(five, "a").tags, five);
  const over = addTag(five, "f");
  assert.deepEqual(over.tags, five);
  assert.ok(over.error);
  const bad = addTag([], "#");
  assert.deepEqual(bad.tags, []);
  assert.ok(bad.error);
});

test("タグがないときは tags を送らない", () => {
  const payload = {
    name: "ツナ缶",
    quantity_type: "count",
    quantity: 1,
    unit_code: "can",
  } as unknown as StockCreate;
  assert.equal("tags" in withTags(payload, []), false);
  assert.deepEqual(withTags(payload, ["キャンプ"]).tags, ["キャンプ"]);
});

test("一覧のタグを集めて、タグでしぼる(tags がない古いお試しデータも動く)", () => {
  const items = [stock("1", ["キャンプ", "体調不良"]), stock("2"), stock("3", ["体調不良"])];
  assert.deepEqual(collectTags(items), ["キャンプ", "体調不良"]);
  assert.deepEqual(
    filterByTag(items, "体調不良").map((s) => s.id),
    ["1", "3"],
  );
  assert.equal(filterByTag(items, null).length, 3);
});
