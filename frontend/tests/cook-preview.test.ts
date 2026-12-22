import assert from "node:assert/strict";
import test from "node:test";
import {
  buildCompleteRequest,
  buildCookPreview,
  canConfirm,
  nextLowerLevel,
} from "../lib/cook/preview";
import type { CookStockUse } from "../lib/cook/types";
import type { Stock } from "../lib/stock/types";

function stock(changes: Partial<Stock> = {}): Stock {
  return {
    id: "101",
    version: 1,
    name: "さば缶",
    quantity_type: "count",
    quantity: 2,
    unit_code: "can",
    remaining_level: null,
    content_amount: null,
    content_unit: null,
    expires_on: "2027-07-31",
    expiry_precision: "month",
    expiry_type: "best_before",
    category_major_code: "fish",
    category_major_custom: null,
    category_minor_code: "canned_fish",
    storage_location_code: null,
    ...changes,
  };
}

function use(changes: Partial<CookStockUse> = {}): CookStockUse {
  return {
    stock_id: "101",
    stock_version: 1,
    stock_name: "さば缶",
    expires_on: "2027-07-31",
    expiry_precision: "month",
    quantity: 1,
    unit_code: "can",
    calculation_status: "verified",
    ...changes,
  };
}

const bag = stock({
  id: "102",
  name: "お米",
  quantity_type: "bulk",
  quantity: null,
  unit_code: null,
  remaining_level: "full",
  expires_on: "2027-01-31",
});
const bagUse = use({
  stock_id: "102",
  stock_name: "お米",
  quantity: null,
  unit_code: null,
  expires_on: "2027-01-31",
});

test("数で管理: 減る前 → 減ったあと", () => {
  const [row] = buildCookPreview([use()], [stock()]);
  assert.equal(row.status, "ok");
  assert.deepEqual([row.before, row.after, row.shortage], [2, 1, 0]);
});

test("たりないときは 0 にして、たりない数を出す(マイナスにしない)", () => {
  const [row] = buildCookPreview([use({ quantity: 3 })], [stock()]);
  assert.deepEqual([row.before, row.after, row.shortage], [2, 0, 1]);
});

test("期限が近い順に並べる", () => {
  const rows = buildCookPreview([use(), bagUse], [stock(), bag]);
  assert.deepEqual(
    rows.map((r) => r.use.stock_id),
    ["102", "101"],
  );
  assert.equal(rows[0].kind, "bulk");
});

test("在庫が消えていたら missing、version がちがえば changed で、減らせない", () => {
  const missing = buildCookPreview([use()], []);
  assert.equal(missing[0].status, "missing");
  const changed = buildCookPreview([use()], [stock({ version: 2 })]);
  assert.equal(changed[0].status, "changed");
  assert.equal(canConfirm(changed, {}), false);
});

test("量が計算できないときは 0 と見なさない(unknown)", () => {
  const [row] = buildCookPreview(
    [use({ calculation_status: "unknown", quantity: null })],
    [stock()],
  );
  assert.equal(row.status, "unknown");
  assert.equal(row.after, null);
  // 減らさないので、送る中身にも入れない(「作った」の記録だけはできる)
  assert.deepEqual(buildCompleteRequest("s1", "k1", [row], {}).expected_stock_versions, []);
});

test("大袋は残量を選ぶまで「減らす」を押せない", () => {
  const rows = buildCookPreview([bagUse], [bag]);
  assert.equal(canConfirm(rows, {}), false);
  assert.equal(canConfirm(rows, { "102": "empty" }), true);
});

test("大袋のはじめの残量は1つ下(少し → なくなった)", () => {
  assert.equal(nextLowerLevel("full"), "half");
  assert.equal(nextLowerLevel("half"), "low");
  assert.equal(nextLowerLevel("low"), "empty");
});

test("送る中身: 全部の在庫の version と、大袋の残量を付ける(API設計 §7-6)", () => {
  const rows = buildCookPreview([use(), bagUse], [stock(), bag]);
  const req = buildCompleteRequest("601", "cook-key-1", rows, { "102": "half" });
  assert.deepEqual(req, {
    suggestion_id: "601",
    idempotency_key: "cook-key-1",
    expected_stock_versions: [
      { stock_id: "102", version: 1 },
      { stock_id: "101", version: 1 },
    ],
    bulk_remaining_updates: [{ stock_id: "102", remaining_level: "half" }],
  });
});

test("減らす在庫がないときも「作った」を押せる(記録だけする。#138)", () => {
  assert.equal(canConfirm([], {}), true);
  const rows = buildCookPreview(
    [use({ quantity: null, calculation_status: "unknown" })],
    [stock()],
  );
  assert.equal(canConfirm(rows, {}), true);
  assert.deepEqual(buildCompleteRequest("s1", "k1", rows, {}).expected_stock_versions, []);
});

test("量がわからない在庫・見つからない在庫は減らさず、送る中身にも入れない(#136)", () => {
  const rows = buildCookPreview(
    [
      use(),
      use({ stock_id: "103", stock_name: "ツナ缶", quantity: null, calculation_status: "unknown" }),
      use({ stock_id: "104", stock_name: "消えた缶" }),
    ],
    [stock(), stock({ id: "103", name: "ツナ缶" })],
  );
  assert.deepEqual(
    rows.map((r) => r.status),
    ["ok", "unknown", "missing"],
  );
  assert.equal(canConfirm(rows, {}), true);
  const req = buildCompleteRequest("601", "cook-key-2", rows, {});
  assert.deepEqual(req.expected_stock_versions, [{ stock_id: "101", version: 1 }]);
});

test("提案のあとで変わった在庫が1つでもあれば「減らす」を押せない", () => {
  const rows = buildCookPreview(
    [use(), use({ stock_id: "103" })],
    [stock(), stock({ id: "103", version: 2 })],
  );
  assert.equal(canConfirm(rows, {}), false);
});

test("期限なしの在庫は最後に並べる", () => {
  const rows = buildCookPreview(
    [use({ stock_id: "103", expires_on: null, expiry_precision: null }), use()],
    [stock(), stock({ id: "103", expires_on: null, expiry_precision: null })],
  );
  assert.deepEqual(
    rows.map((r) => r.use.stock_id),
    ["101", "103"],
  );
});

test("消された在庫(stock_id・stock_version が null、#120)は見つからない扱いで、送らない", () => {
  const gone = use({ stock_id: null, stock_version: null, stock_name: "消したツナ缶" });
  const rows = buildCookPreview([gone, use()], [stock()]);
  const goneRow = rows.find((r) => r.use.stock_name === "消したツナ缶");
  assert.equal(goneRow?.status, "missing");
  assert.equal(goneRow?.stock, null);
  assert.equal(canConfirm(rows, {}), true);
  const req = buildCompleteRequest("s1", "k1", rows, {});
  assert.deepEqual(req.expected_stock_versions, [{ stock_id: "101", version: 1 }]);
});

test("stock_version だけ null の行も減らさない", () => {
  const rows = buildCookPreview([use({ stock_version: null })], [stock()]);
  assert.equal(rows[0].status, "missing");
  assert.deepEqual(buildCompleteRequest("s1", "k1", rows, {}).expected_stock_versions, []);
});
