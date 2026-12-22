// プランの画面の「今月の利用」の行を確かめる(lib/usage.ts)
// 動かし方:tsc で commonjs に直してから node --test で動かす(tests/run-stock-expiry-tests.cjs と同じやり方)
import assert from "node:assert/strict";
import test from "node:test";
import { trialPlanNote, trialWelcomeNote, usageLines, type Usage } from "../lib/usage";

const usage = (photoPeriod: "day" | "month"): Usage => ({
  photo: { period: photoPeriod, limit: 30, used: 4, remaining: 26 },
  recipe: { period: "month", limit: 60, used: 12, remaining: 48 },
});

test("ふだんは、写真とレシピの提案の回数を出す", () => {
  assert.deepEqual(usageLines(usage("month")), [
    { label: "写真", count: 4 },
    { label: "レシピの提案", count: 12 },
  ]);
});

test("お試し中の写真は、今日の回数だとわかるように書く", () => {
  assert.equal(usageLines(usage("day"))[0].label, "写真(今日)");
});

test("お試しの案内の回数は、API の limit から出す(画面に数字を書かない)", () => {
  assert.equal(trialPlanNote(usage("day")), "写真は1日30回まで、有料の機能も使えます。");
  assert.match(trialWelcomeNote(usage("day")), /写真を1日30回まで使えます/);
});

test("回数が読みこめない・お試し中でないときは、数字を出さない", () => {
  assert.equal(trialPlanNote(null), "写真の読み取りも、有料の機能も使えます。");
  assert.equal(trialPlanNote(usage("month")), "写真の読み取りも、有料の機能も使えます。");
  assert.doesNotMatch(trialWelcomeNote(null), /\d+回まで/);
});
