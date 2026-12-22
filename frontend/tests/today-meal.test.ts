import assert from "node:assert/strict";
import test from "node:test";
import {
  nextCandidate,
  waterAmount,
  stockAmount,
  todayErrorMessage,
  type TodayMealResponse,
} from "../lib/today-meal";
import { loadMockTodayMeal, mockTodayPreview } from "../lib/today-meal.mock";

test("mock scenarios follow the draft shape and keep the original result on a simulated failure", async () => {
  const single = await loadMockTodayMeal("single");
  assert.equal(single.suggestions.length, 1);
  const multi = await loadMockTodayMeal("multiple");
  assert.equal(multi.suggestions.length, 3);
  assert.ok(
    multi.suggestions.every(
      (item) => /^\d+$/.test(item.recipe_id) && /^\d+$/.test(item.suggestion_id),
    ),
  );
  const none: TodayMealResponse = await loadMockTodayMeal("empty");
  assert.equal(none.status, "not_found");
  assert.deepEqual(none.suggestions, []);
  assert.equal(none.water.stock_available_ml, null);
  assert.equal(none.water.stock_known_ml, 6000);
  const stale = mockTodayPreview("stale");
  assert.equal(stale.previous?.status, "success");
  await assert.rejects(stale.load, { code: "network" });
});

test("the next candidate wraps within loaded candidates", () => {
  assert.deepEqual([nextCandidate(0, 3), nextCandidate(1, 3), nextCandidate(2, 3)], [1, 2, 0]);
  assert.equal(nextCandidate(0, 1), 0);
  assert.equal(nextCandidate(0, 0), 0);
});

test("unknown and confirmed zero amounts remain distinct and units are only formatted", () => {
  assert.equal(waterAmount(null), "要確認");
  assert.equal(waterAmount(0), "0 L");
  assert.equal(waterAmount(6250), "6.25 L");
  assert.equal(stockAmount(null, "can"), "量を確認してください");
  assert.equal(stockAmount(2, null), "2（単位要確認）");
  assert.equal(stockAmount(2, "can"), "2缶");
});

test("representative errors have distinct messages", async () => {
  for (const code of [
    "network",
    "UNAUTHORIZED",
    "FAMILY_NOT_CONFIGURED",
    "RECIPE_LIMIT_EXCEEDED",
    "AI_OUTPUT_INVALID",
  ] as const) {
    await assert.rejects(() => loadMockTodayMeal(code), { code });
  }
  assert.notEqual(todayErrorMessage("UNAUTHORIZED"), todayErrorMessage("AUTH_SERVICE_UNAVAILABLE"));
  assert.notEqual(
    todayErrorMessage("RECIPE_LIMIT_EXCEEDED"),
    todayErrorMessage("RECIPE_SLOT_BUSY"),
  );
});
