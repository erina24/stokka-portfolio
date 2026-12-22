import { notFound } from "next/navigation";
import { ExistingScreenFrame } from "../../ExistingScreenFrame";
import { RecipeDetailView } from "./RecipeDetailView";

// UI-010 レシピ詳細 /recipes/[id]?suggestion_id=…
// 今日のごはん・3日分のメニューから開くときは suggestion_id を付ける(API設計 §7-5)。
// suggestion_id がないときは、レシピだけを出す(「作った」は出さない)。
// 災害時のメニューから開くときは from=disaster も付き、下のタブは「災害時」を選んだ形にする。
export default async function RecipePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ suggestion_id?: string | string[]; from?: string | string[] }>;
}) {
  const { id } = await params;
  const { suggestion_id, from } = await searchParams;
  // ID は数字の文字列(API設計 1-3)
  if (!/^[0-9]+$/.test(id)) notFound();
  const suggestionId =
    typeof suggestion_id === "string" && /^[0-9]+$/.test(suggestion_id) ? suggestion_id : null;
  return (
    <ExistingScreenFrame current={from === "disaster" ? "disaster" : "recipes"}>
      <RecipeDetailView key={`${id}:${suggestionId}`} recipeId={id} suggestionId={suggestionId} />
    </ExistingScreenFrame>
  );
}
