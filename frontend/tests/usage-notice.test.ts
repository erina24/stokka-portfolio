import assert from "node:assert/strict";
import test from "node:test";
import { usageNotice, type Usage } from "../lib/usage";

function usage(photo: Partial<Usage["photo"]>, recipe: Partial<Usage["recipe"]>): Usage {
  return {
    photo: { period: "month", limit: 5, used: 0, remaining: 5, ...photo },
    recipe: { period: "month", limit: 30, used: 0, remaining: 30, ...recipe },
  };
}

test("写真:お試し中は今日ののこり、お試しのあとは今月ののこりをいつも出す", () => {
  assert.equal(
    usageNotice(usage({ period: "day", limit: 30, remaining: 28 }, {}), "photo"),
    "お試し期間中｜今日のこり28回",
  );
  assert.equal(usageNotice(usage({ remaining: 5 }, {}), "photo"), "今月のこり5回");
  assert.equal(usageNotice(usage({ remaining: 0 }, {}), "photo"), "今月のこり0回");
});

test("レシピ:無料(月30回)はのこり3回から出す", () => {
  assert.equal(usageNotice(usage({}, { remaining: 4 }), "recipe"), null);
  assert.equal(usageNotice(usage({}, { remaining: 3 }), "recipe"), "今月のこり3回");
  assert.equal(usageNotice(usage({}, { remaining: 1 }), "recipe"), "今月のこり1回");
});

test("レシピ:ライト(月60回)はのこり6回から出す", () => {
  assert.equal(usageNotice(usage({}, { limit: 60, remaining: 7 }), "recipe"), null);
  assert.equal(usageNotice(usage({}, { limit: 60, remaining: 6 }), "recipe"), "今月のこり6回");
});

test("お試し中(写真が1日で数える)でも、レシピのお知らせは出す", () => {
  assert.equal(
    usageNotice(usage({ period: "day", limit: 30, remaining: 30 }, { remaining: 2 }), "recipe"),
    "今月のこり2回",
  );
});

test("読みこめないとき・上限がないときは出さない", () => {
  assert.equal(usageNotice(null, "photo"), null);
  assert.equal(usageNotice(usage({ limit: 0, remaining: 0 }, {}), "photo"), null);
});
