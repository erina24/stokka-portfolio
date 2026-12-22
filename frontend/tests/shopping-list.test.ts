import assert from "node:assert/strict";
import test from "node:test";
import {
  formatAmount,
  requestShoppingList,
  shoppingErrorMessage,
  summarizeShoppingList,
} from "../lib/shopping-list";
import { mockShoppingList } from "../lib/shopping-list.mock";

test("reads each day without creating, and only a deliberate action creates a result", async () => {
  const api = mockShoppingList("not-created");
  for (const days of [3, 7] as const) {
    assert.equal((await requestShoppingList(api, days, "get")).result?.status, "not_created");
  }
  const initial = await api.get(7);
  const created = await requestShoppingList(api, 7, "calculate", initial);
  assert.equal(created.result?.status, "saved");
  assert.equal(created.result?.days, 7);
  assert.deepEqual(await api.get(7), created.result);
  assert.equal((await api.get(3)).status, "not_created");
});

test("confirmed zeros, unknown quantities and multiple reasons remain distinct", async () => {
  const both = await mockShoppingList("both").get(3);
  assert.equal(formatAmount(0, "ml", "不明"), "0 L");
  assert.equal(formatAmount(null, "ml", "不明"), "不明");
  assert.equal(formatAmount(2, "meal", "不明"), "2食");
  assert.equal(formatAmount(2, "times", "不明"), "2回");
  assert.ok(both.items.some((item) => item.stock_unknown_reasons.length > 1));
  assert.equal(summarizeShoppingList(both), "check");
  assert.equal(summarizeShoppingList(await mockShoppingList("classification").get(3)), "check");
  assert.equal(summarizeShoppingList(await mockShoppingList("enough").get(3)), "enough");
  assert.equal(summarizeShoppingList(await mockShoppingList("not-created").get(3)), "not_created");
});

test("read-only and failed requests preserve only the prior result for the same period", async () => {
  const readOnly = mockShoppingList("read-only");
  const previous = await readOnly.get(3);
  const denied = await requestShoppingList(readOnly, 3, "calculate", previous);
  assert.equal(denied.result, previous);
  assert.equal(denied.error, "PAID_FEATURE_REQUIRED");

  const calcError = mockShoppingList("calculate-error");
  const prior = await calcError.get(3);
  const failedCalculate = await requestShoppingList(calcError, 3, "calculate", prior);
  assert.equal(failedCalculate.result, prior);
  assert.equal(failedCalculate.error, "network");

  const stale = mockShoppingList("stale");
  const failed = await requestShoppingList(stale, 3, "get", stale.previous);
  assert.equal(failed.result, stale.previous);
  assert.equal(failed.error, "network");
  const otherDays = await requestShoppingList(stale, 7, "get", stale.previous);
  assert.equal(otherDays.result, undefined);
});

test("paid-feature guidance explains update access and retained results", () => {
  assert.equal(
    shoppingErrorMessage("PAID_FEATURE_REQUIRED"),
    "リストの更新は、お試し期間中か、有料プランで使えます。前に作ったリストは見られます。",
  );
});
