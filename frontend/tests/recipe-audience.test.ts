import assert from "node:assert/strict";
import test from "node:test";
import { recipeAudience } from "../lib/recipe/audience";

const family = [
  { member_id: "1", age_group: "adult" },
  { member_id: "2", age_group: "elementary" },
  { member_id: "3", age_group: "infant" },
  { member_id: "4", age_group: "preschool" },
];

test("3日分と同じ「大人1人・小学生1人」の形で出す", () => {
  assert.equal(recipeAudience(["1", "2"], family), "大人1人・小学生1人");
  assert.equal(
    recipeAudience(["1", "2", "4"], family),
    "大人1人・小学生1人・未就学児（3歳以上）1人",
  );
});

test("0〜2歳は数えない(3日分の age_group_counts と同じ)", () => {
  assert.equal(recipeAudience(["1", "3"], family), "大人1人");
  assert.equal(recipeAudience(["3"], family), null);
});

test("出せないときは null(「1.8人分」にもどさない・まちがった数を出さない)", () => {
  assert.equal(recipeAudience(null, family), null);
  assert.equal(recipeAudience([], family), null);
  assert.equal(recipeAudience(["1"], null), null);
  assert.equal(recipeAudience(["1", "99"], family), null);
});
