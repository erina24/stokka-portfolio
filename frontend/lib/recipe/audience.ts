import { formatMealAudience, type AgeGroupCounts } from "../three-day-meal";

// レシピ詳細(UI-010)の「だれの分か」の表示(12/7 議事録:「1.8人分」→「大人1人・小学生1人」)。
// 3日分の一覧(#195 の age_group_counts)と同じ数え方にする:
// - 提案の1食の member_ids(GET /v1/recipes/{id}?suggestion_id=… の suggestion.member_ids)を、家族の年齢区分で数える
// - 0〜2歳(infant)は食事の量が0人分なので数えない
// - 数量計算の人数(servings、大人1・子ども0.8 の合計)はそのまま。ここは表示だけ
// 画面に関係しない計算なので、テストしやすいようにここに分けている。

export type AudienceMember = { member_id: string | null; age_group: string };

/**
 * 「大人1人・小学生1人」の文字を返す。出せないときは null(画面ではタグを出さない)。
 * - member_ids がない(古い提案)・家族が取れなかった → null
 * - 提案のあとで家族から外れた人がいる → 数をまちがえないように null
 * - 0〜2歳だけ → 数える人がいないので null
 */
export function recipeAudience(
  memberIds: readonly string[] | null | undefined,
  members: readonly AudienceMember[] | null,
): string | null {
  if (!memberIds || memberIds.length === 0 || !members) return null;
  const ageGroupOf = new Map<string, string>();
  for (const m of members) if (m.member_id !== null) ageGroupOf.set(m.member_id, m.age_group);
  const counts: AgeGroupCounts = { adult: 0, elementary: 0, preschool: 0 };
  for (const id of memberIds) {
    const group = ageGroupOf.get(id);
    if (group === undefined) return null;
    if (group === "infant") continue;
    if (!(group in counts)) return null;
    counts[group as keyof AgeGroupCounts] += 1;
  }
  return formatMealAudience(counts) || null;
}
