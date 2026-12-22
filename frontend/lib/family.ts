// 家族の条件の画面(UI-004)で使う型と、画面に関係しない計算(テストしやすいように分けている)
// - API:GET・PUT /v1/family(#99)・GET /v1/food-tags(#126)
// - 決まりの出どころ:画面設計 UI-004/API の入出力(backend/schemas/family.py)

export type AgeGroup = "adult" | "elementary" | "preschool" | "infant";
export type DislikeKind = "ingredient" | "flavor";
export type CookingMinutes = 10 | 20 | 30;

// 苦手な物1つ。候補から選んだら tag_code あり、自由入力なら null
// group_code は、グループの中の「このグループで自由入力」から入れたときだけ
export type Dislike = {
  kind: DislikeKind;
  name: string;
  tag_code: string | null;
  group_code: string | null;
};

export type Member = {
  member_id: string | null; // null=新しく足す人
  nickname: string | null;
  age_group: AgeGroup;
  dislikes: Dislike[];
};

export type FamilyResponse = {
  cooking_time_minutes: CookingMinutes | null;
  members: Member[];
  family_setup_complete: boolean;
};

export type FoodTag = { code: string; name: string };
export type FoodTags = {
  ingredient_groups: { group_code: string; name: string; tags: FoodTag[] }[];
  ungrouped_ingredients: FoodTag[];
  flavors: FoodTag[];
};

// 新しく選ぶ候補に出さない苦手な物のコード(12/7 議事録:「すっぱめ」を消す)
// ほかにも出したくない候補が出てきたら、ここにコードを足す。言い方を変えたいだけなら food_tags.json の名前を直して seed
export const HIDDEN_FOOD_TAG_CODES: readonly string[] = ["sour"];

// その人がもう選んでいる候補は、出さない候補でも残す(画面で確かめて外せるように・#205 えなさん)
export function visibleFoodTags(tags: FoodTags, member?: Pick<Member, "dislikes">): FoodTags {
  const chosen = (code: string) => member?.dislikes.some((d) => d.tag_code === code) ?? false;
  const show = (tag: FoodTag) => !HIDDEN_FOOD_TAG_CODES.includes(tag.code) || chosen(tag.code);
  return {
    ingredient_groups: tags.ingredient_groups.map((group) => ({
      ...group,
      tags: group.tags.filter(show),
    })),
    ungrouped_ingredients: tags.ungrouped_ingredients.filter(show),
    flavors: tags.flavors.filter(show),
  };
}

// 画面のフォーム。調理時間は、まだ選んでいないときは null
export type FamilyForm = { cooking_time_minutes: CookingMinutes | null; members: Member[] };

export const AGE_GROUPS: { value: AgeGroup; label: string }[] = [
  { value: "adult", label: "大人" },
  { value: "elementary", label: "小学生" },
  { value: "preschool", label: "未就学児(3歳以上)" },
  { value: "infant", label: "0〜2歳" },
];
export const COOKING_MINUTES: CookingMinutes[] = [10, 20, 30];
export const MAX_MEMBERS = 10;
export const MAX_NICKNAME = 10;
export const MAX_DISLIKE_NAME = 20;

export function emptyMember(): Member {
  return { member_id: null, nickname: null, age_group: "adult", dislikes: [] };
}

// GET の結果をフォームにする。家族がまだいないときは、大人1人から始める
export function toForm(family: FamilyResponse): FamilyForm {
  return {
    cooking_time_minutes: family.cooking_time_minutes,
    members: family.members.length > 0 ? family.members : [emptyMember()],
  };
}

const sameDislike = (a: Dislike, b: Dislike) =>
  a.kind === b.kind &&
  (a.tag_code !== null ? a.tag_code === b.tag_code : b.tag_code === null && a.name === b.name);

export function hasDislike(member: Member, dislike: Dislike): boolean {
  return member.dislikes.some((d) => sameDislike(d, dislike));
}

// 候補のチェックを入れる・外す(同じ物は1つだけ)
export function toggleDislike(member: Member, dislike: Dislike): Member {
  const dislikes = hasDislike(member, dislike)
    ? member.dislikes.filter((d) => !sameDislike(d, dislike))
    : [...member.dislikes, dislike];
  return { ...member, dislikes };
}

// 自由入力を足す。空・長すぎ・もう入っている物は足さない(足せなければ null)
export function addFreeDislike(
  member: Member,
  name: string,
  groupCode: string | null,
): Member | null {
  const trimmed = name.trim();
  if (!trimmed || [...trimmed].length > MAX_DISLIKE_NAME) return null;
  const dislike: Dislike = {
    kind: "ingredient",
    name: trimmed,
    tag_code: null,
    group_code: groupCode,
  };
  if (hasDislike(member, dislike)) return null;
  return { ...member, dislikes: [...member.dislikes, dislike] };
}

// 保存の前にまとめてチェックする(画面設計 4-3:保存ボタンを押したときにまとめてチェック)
// 返すのは「項目の名前 → 赤い文字で出す文」
export function validate(form: FamilyForm): Record<string, string> {
  const errors: Record<string, string> = {};
  if (form.cooking_time_minutes === null) errors.cooking = "調理時間を選んでください";
  if (form.members.length === 0) errors.members = "家族を1人以上入れてください";
  if (form.members.length > MAX_MEMBERS) errors.members = `家族は${MAX_MEMBERS}人までです`;
  form.members.forEach((m, i) => {
    if (m.nickname && [...m.nickname.trim()].length > MAX_NICKNAME) {
      errors[`nickname-${i}`] = `呼び名は${MAX_NICKNAME}文字までです`;
    }
  });
  return errors;
}

// PUT /v1/family に送る形にする(呼び名の空白だけは null にする)
export function toPutRequest(form: FamilyForm) {
  return {
    cooking_time_minutes: form.cooking_time_minutes,
    members: form.members.map((m) => ({
      member_id: m.member_id,
      nickname: m.nickname?.trim() || null,
      age_group: m.age_group,
      dislikes: m.dislikes,
    })),
  };
}
