import assert from "node:assert/strict";
import test from "node:test";
import { mealRows, babyStockMessage, loadPlan } from "../lib/three-day-meal";
import { mockThreeDayPreview } from "../lib/three-day-meal.mock";

test("all modes preserve nine slots, recipe IDs and confirmed zeros", async () => {
  for (const mode of ["normal", "no_fire", "no_cooking_water"] as const) {
    const result = await mockThreeDayPreview("success").load(mode);
    assert.equal(result.mode, mode);
    assert.equal(result.planned_meals, 9);
    assert.equal(mealRows(result).flat().length, 9);
    assert.ok(result.meals.every((meal) => meal.suggestion_id !== result.plan_id));
    assert.equal(result.water.cooking_required_ml, mode === "no_cooking_water" ? 0 : 350);
  }
});

test("partial and empty responses preserve reasons, unknown quantities and infant states", async () => {
  const partial = await mockThreeDayPreview("partial").load("normal");
  assert.equal(partial.planned_meals, 7);
  assert.equal(mealRows(partial)[1][2]?.reason, "ストックが不足しています");
  assert.equal(partial.water.stock_available_ml, null);
  assert.equal(partial.shortages[0]?.missing_quantity, null);
  assert.notEqual(babyStockMessage(null), babyStockMessage([]));
  const empty = await mockThreeDayPreview("empty").load("normal");
  assert.equal(empty.planned_meals, 0);
  assert.equal(
    mealRows(empty)
      .flat()
      .filter((item) => item?.meal).length,
    0,
  );
  assert.ok(empty.water.reference_required_ml > 0);
});

test("failed requests keep previous results without relabeling their mode", async () => {
  const fixture = mockThreeDayPreview("stale");
  const state = await loadPlan(fixture.load, "no_fire", fixture.previous);
  assert.equal(state.result, fixture.previous);
  assert.equal(state.result?.mode, "normal");
  assert.equal(state.error, "network");
});
