// 家族の条件の画面(UI-004)の計算を確かめる(lib/family.ts)
// 動かし方(例):node --test --experimental-strip-types で、tests/recommended-stock.test.ts と同じように動かす
import assert from "node:assert/strict";
import test from "node:test";
import {
  addFreeDislike,
  emptyMember,
  toForm,
  toPutRequest,
  toggleDislike,
  validate,
  visibleFoodTags,
  type Dislike,
} from "../lib/family";

const piman: Dislike = {
  kind: "ingredient",
  name: "ピーマン",
  tag_code: "piman",
  group_code: null,
};

test("家族がまだいないときは、大人1人から始める", () => {
  const form = toForm({ cooking_time_minutes: null, members: [], family_setup_complete: false });
  assert.deepEqual(form.members, [emptyMember()]);
  assert.equal(form.cooking_time_minutes, null);
});

test("候補のチェックは、入れる・外すができて、同じ物は1つだけ", () => {
  const once = toggleDislike(emptyMember(), piman);
  assert.equal(once.dislikes.length, 1);
  assert.equal(toggleDislike(once, piman).dislikes.length, 0);
});

test("自由入力は、空・21文字以上・もう入っている物を足さない", () => {
  const member = emptyMember();
  assert.equal(addFreeDislike(member, "  ", null), null);
  assert.equal(addFreeDislike(member, "あ".repeat(21), null), null);
  const added = addFreeDislike(member, " しいたけ ", "vegetable_mushroom");
  assert.ok(added);
  assert.deepEqual(added.dislikes[0], {
    kind: "ingredient",
    name: "しいたけ",
    tag_code: null,
    group_code: "vegetable_mushroom",
  });
  assert.equal(addFreeDislike(added, "しいたけ", "vegetable_mushroom"), null);
});

test("保存の前のチェック:調理時間と家族の人数", () => {
  const errors = validate({ cooking_time_minutes: null, members: [] });
  assert.ok(errors.cooking);
  assert.ok(errors.members);
  const eleven = Array.from({ length: 11 }, emptyMember);
  assert.ok(validate({ cooking_time_minutes: 20, members: eleven }).members);
  assert.deepEqual(validate({ cooking_time_minutes: 20, members: [emptyMember()] }), {});
});

test("送るときは、呼び名の空白だけを null にする", () => {
  const body = toPutRequest({
    cooking_time_minutes: 10,
    members: [
      { ...emptyMember(), nickname: "  " },
      { ...emptyMember(), nickname: " ママ " },
    ],
  });
  assert.equal(body.members[0].nickname, null);
  assert.equal(body.members[1].nickname, "ママ");
});

test("画面に出さない候補(すっぱめ)は、味付けからも食材からも外す", () => {
  const shown = visibleFoodTags({
    ingredient_groups: [
      {
        group_code: "veg",
        name: "野菜・きのこ",
        tags: [
          { code: "piman", name: "ピーマン" },
          { code: "sour", name: "すっぱめ" },
        ],
      },
    ],
    ungrouped_ingredients: [{ code: "sour", name: "すっぱめ" }],
    flavors: [
      { code: "spicy", name: "からい" },
      { code: "sour", name: "すっぱめ" },
    ],
  });
  assert.deepEqual(shown.flavors, [{ code: "spicy", name: "からい" }]);
  assert.deepEqual(shown.ingredient_groups[0].tags, [{ code: "piman", name: "ピーマン" }]);
  assert.deepEqual(shown.ungrouped_ingredients, []);
});

test("もう選んでいる「すっぱめ」は残して、外して保存できる", () => {
  const sour: Dislike = { kind: "flavor", name: "すっぱめ", tag_code: "sour", group_code: null };
  const tags = {
    ingredient_groups: [],
    ungrouped_ingredients: [],
    flavors: [
      { code: "spicy", name: "からい" },
      { code: "sour", name: "すっぱめ" },
    ],
  };
  const member = { ...emptyMember(), dislikes: [sour] };
  // 選んでいる人には出る(確かめて外せる)
  assert.deepEqual(
    visibleFoodTags(tags, member).flavors.map((t) => t.code),
    ["spicy", "sour"],
  );
  // 外して保存すると、送る中身から消える
  const removed = toggleDislike(member, sour);
  const body = toPutRequest({ cooking_time_minutes: 20, members: [removed] });
  assert.deepEqual(body.members[0].dislikes, []);
  // 外したあとは、新しく選ぶ候補にも出ない
  assert.deepEqual(
    visibleFoodTags(tags, removed).flavors.map((t) => t.code),
    ["spicy"],
  );
});
