import assert from "node:assert/strict";
import test from "node:test";
import { stockToForm, toStockEditRequest, toStockPatch } from "../lib/stock/edit";
import type { Stock } from "../lib/stock/types";

function stock(overrides: Partial<Stock> = {}): Stock {
  return {
    id: "12",
    version: 3,
    name: "さば水煮缶",
    quantity_type: "count",
    quantity: 3,
    unit_code: "can",
    remaining_level: null,
    content_amount: 190,
    content_unit: "g",
    expires_on: "2027-03-31",
    expiry_precision: "day",
    expiry_type: "best_before",
    category_major_code: "fish",
    category_major_custom: null,
    category_minor_code: "canned_fish_in_water",
    storage_location_code: "kitchen",
    tags: ["キャンプ"],
    ...overrides,
  };
}

test("いまの備蓄を、登録画面と同じ入力欄の値にする", () => {
  const form = stockToForm(stock());
  assert.equal(form.name, "さば水煮缶");
  assert.equal(form.quantity, "3");
  assert.equal(form.expires_on, "2027-03-31");
  assert.equal(form.month_only, false);
  assert.equal(form.content_amount, "190");
  assert.equal(form.storage_location_code, "kitchen");
});

test("年・月だけの期限は、月の入力欄に入れる", () => {
  const form = stockToForm(stock({ expires_on: "2027-02-28", expiry_precision: "month" }));
  assert.equal(form.month_only, true);
  assert.equal(form.expires_month, "2027-02");
  assert.equal(form.expires_on, "");
});

test("変えずに保存すると、いまと同じ中身を送る(version とタグ付き・写真の印なし)", () => {
  const current = stock();
  const result = toStockEditRequest(stockToForm(current));
  assert.equal(result.ok, true);
  if (!result.ok) return;
  const patch = toStockPatch(result.payload, current, ["キャンプ"]);
  assert.deepEqual(patch, {
    name: "さば水煮缶",
    category_major_code: "fish",
    category_major_custom: null,
    category_minor_code: "canned_fish_in_water",
    storage_location_code: "kitchen",
    expires_on: "2027-03-31",
    expiry_precision: "day",
    expiry_type: "best_before",
    content_amount: 190,
    content_unit: "g",
    quantity_type: "count",
    quantity: 3,
    unit_code: "can",
    expected_version: 3,
    tags: ["キャンプ"],
  });
  assert.equal("input_method" in patch, false);
});

test("在庫が0なら期限を消せる(3つとも null)。在庫があるときは消せない", () => {
  const empty = { ...stockToForm(stock()), quantity: "0", expires_on: "" };
  const ok = toStockEditRequest(empty);
  assert.equal(ok.ok, true);
  if (ok.ok) {
    assert.equal(ok.payload.expires_on, null);
    assert.equal(ok.payload.expiry_precision, null);
    assert.equal(ok.payload.expiry_type, null);
  }
  const ng = toStockEditRequest({ ...empty, quantity: "2" });
  assert.equal(ng.ok, false);
});

test("大袋は「なくなった」も選べる", () => {
  const bulk = stock({
    quantity_type: "bulk",
    quantity: null,
    unit_code: null,
    remaining_level: "half",
  });
  const result = toStockEditRequest({ ...stockToForm(bulk), remaining_level: "empty" });
  assert.equal(result.ok, true);
  if (result.ok) {
    assert.equal(result.payload.quantity_type, "bulk");
    assert.equal("quantity" in result.payload, false);
  }
});

test("そのほか(other)から別の分類へ変えると、自由分類名は null で送る", () => {
  const other = stock({
    category_major_code: "other",
    category_major_custom: "非常食セット",
    category_minor_code: null,
  });
  const result = toStockEditRequest({ ...stockToForm(other), category_major_code: "fish" });
  assert.equal(result.ok, true);
  if (result.ok) assert.equal(result.payload.category_major_custom, null);
});

test("期限なしの備蓄を開くと、期限の種類は「賞味期限」から始まる。日付を入れなければ null のまま", () => {
  const undated = stock({
    quantity: 0,
    expires_on: null,
    expiry_precision: null,
    expiry_type: null,
  });
  const form = stockToForm(undated);
  assert.equal(form.expiry_type, "best_before");
  const keep = toStockEditRequest(form);
  assert.equal(keep.ok, true);
  if (keep.ok) assert.equal(keep.payload.expiry_type, null);
  const dated = toStockEditRequest({ ...form, quantity: "1", expires_on: "2027-05-31" });
  assert.equal(dated.ok, true);
  if (dated.ok) assert.equal(dated.payload.expiry_type, "best_before");
});

test("期限が入っていて種類だけ空の備蓄は、「わからない」のまま(かってに変えない)", () => {
  const form = stockToForm(stock({ expiry_type: null }));
  assert.equal(form.expiry_type, "");
});
