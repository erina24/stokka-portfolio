"use client";

import Image from "next/image";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Icon } from "@/app/items/Icon";
import { CookConfirmDialog } from "@/components/cook/CookConfirmDialog";
import { ApiError, recipeApi } from "@/lib/recipe/api";
import { recipeAudience } from "@/lib/recipe/audience";
import { getAudienceMembers } from "@/lib/recipe/family-members";
import type { RecipeDetail, RecipeMode } from "@/lib/recipe/types";
import { stockAmount } from "@/lib/today-meal";
import { STOCK_API_MODE } from "@/lib/stock/api";
import { formatExpiry } from "@/lib/stock/expiry";
import styles from "./recipe.module.css";

// UI-010 レシピ詳細(画面設計 UI-010・12/12 最新モックの「レシピ詳細」)
// - レシピ名/調理時間/だれの分か(提案から開いたときは「大人1人・小学生1人」、12/7 議事録)/作り方の種類
// - ストックから使うもの(どの食品・期限・数)/追加で用意するもの/作り方(番号つき)
// - 被災時の表示(電子レンジ・火を使うか/調理の水の量)
// - 「作った」→ 確認のポップアップ(components/cook/CookConfirmDialog)
// - 下にアレルギーの2行
export function RecipeDetailView({
  recipeId,
  suggestionId,
}: {
  recipeId: string;
  suggestionId: string | null;
}) {
  const [recipe, setRecipe] = useState<RecipeDetail | null>(null);
  const [audience, setAudience] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [cookOpen, setCookOpen] = useState(false);

  const load = useCallback(async () => {
    setRecipe(null);
    setAudience(null);
    setError(null);
    try {
      // 家族は「大人1人・小学生1人」を出すためだけに使う。取れなくてもレシピは出す(null になる)
      const [detail, members] = await Promise.all([
        recipeApi.getRecipe(recipeId, suggestionId),
        suggestionId ? getAudienceMembers() : Promise.resolve(null),
      ]);
      setAudience(recipeAudience(detail.suggestion?.member_ids, members));
      setRecipe(detail);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "UNKNOWN", ""));
    }
  }, [recipeId, suggestionId]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className={styles.page}>
      <BackButton />
      {/* レシピ詳細の API につなぐまでは、表示例だと分かるようにする(えなさん #146 のお願い) */}
      {STOCK_API_MODE === "mock" && (
        <p className={styles.preview}>
          表示例です。実際のレシピデータではありません。「作った」で減るのは、お試しデータのストックです。
        </p>
      )}
      {error ? (
        <LoadError error={error} onRetry={() => void load()} />
      ) : recipe === null ? (
        <p className="rs-loading" aria-live="polite">
          読みこみ中…
        </p>
      ) : (
        <>
          <RecipeBody recipe={recipe} audience={audience} onCook={() => setCookOpen(true)} />
          {recipe.suggestion && (
            <CookConfirmDialog
              open={cookOpen}
              recipeId={recipe.recipe_id}
              recipeName={recipe.name}
              suggestionId={recipe.suggestion.suggestion_id}
              stockUses={recipe.suggestion.stock_uses}
              onClose={() => setCookOpen(false)}
            />
          )}
        </>
      )}
      <p className={styles.allergy}>
        アレルギーには対応していません。苦手なものに登録お願いします。
        <br />※ 商品の中の材料までは確認できません。原材料表示を必ず確かめてください。
      </p>
    </div>
  );
}

// モックの「戻る」。来た画面(今日のごはん・災害時のメニュー)へ戻る。直接開いたときはストック一覧へ
function BackButton() {
  const router = useRouter();
  return (
    <button
      type="button"
      className={styles.back}
      onClick={() => (window.history.length > 1 ? router.back() : router.push("/items"))}
    >
      <Icon name="back" size={16} />
      戻る
    </button>
  );
}

function RecipeBody({
  recipe,
  audience,
  onCook,
}: {
  recipe: RecipeDetail;
  audience: string | null;
  onCook: () => void;
}) {
  const s = recipe.suggestion;
  return (
    <>
      <h1 className={styles.heading}>{recipe.name}</h1>
      <ul className={styles.tags} aria-label="調理時間・人数・作り方">
        <li>
          <ClockIcon />
          {recipe.cooking_minutes}分
        </li>
        {/* 提案から開いたときは、3日分の一覧と同じ「大人1人・小学生1人」(12/7 議事録)。
            「1.8人分」のような計算用の人数(suggestion.servings)は出さない。出せないときはタグなし */}
        {s ? (
          audience && (
            <li>
              <Icon name="users" size={12} />
              {audience}
            </li>
          )
        ) : (
          <li>
            <Icon name="users" size={12} />
            {formatServings(recipe.servings)}人分
          </li>
        )}
        {/* 提案から開いたときは提案の作り方、ないときはレシピの作り方 */}
        {s ? (
          <li>
            <FlameIcon />
            {MODE_LABEL[s.mode]}
          </li>
        ) : (
          recipe.cooking_method && (
            <li>
              <FlameIcon />
              {methodLabel(recipe.cooking_method)}
            </li>
          )
        )}
      </ul>

      {/* 絵はモックと同じく、見本のレシピ(901)だけ。レシピの写真はまだ DB にない。
          今日のごはんの絵(stokka-today-meal.svg)は右寄せ用なので、まん中にそろえた絵を使う */}
      {recipe.recipe_id === "901" && (
        <div className={styles.hero}>
          <Image src="/recipe-sample-meal.svg" alt="" width={160} height={140} />
        </div>
      )}

      {s ? (
        <>
          <Section title="ストックから使うもの">
            {s.stock_uses.length === 0 ? (
              <p className={styles.sub}>ストックから使うものはありません。</p>
            ) : (
              <ul className={styles.ingredients}>
                {s.stock_uses.map((u, i) => (
                  <li key={u.stock_id ?? `gone-${i}`} className={styles.ingredient}>
                    <span>
                      {u.stock_name} <small>{formatExpiry(u.expires_on, u.expiry_precision)}</small>
                    </span>
                    <b>
                      {u.quantity === null ? "残量で確認" : stockAmount(u.quantity, u.unit_code)}
                    </b>
                  </li>
                ))}
              </ul>
            )}
          </Section>
          {s.additional_ingredients === null ? (
            // 追加で用意するものがまだ保存されていない提案(#120)。登録の材料をそのまま出す
            <MasterIngredients recipe={recipe} />
          ) : (
            s.additional_ingredients.length > 0 && (
              <Section title="追加で用意するもの">
                <p className={styles.sub}>
                  {s.additional_ingredients.map(ingredientText).join("・")}
                </p>
              </Section>
            )
          )}
        </>
      ) : (
        <MasterIngredients recipe={recipe} />
      )}

      <Section title="作り方">
        <ol className={styles.steps}>
          {recipe.steps.map((step, i) => (
            <li key={i}>{step}</li>
          ))}
        </ol>
        {disasterHint(recipe) && <p className={styles.hint}>{disasterHint(recipe)}</p>}
        {recipe.note && <p className={styles.hint}>{recipe.note}</p>}
      </Section>

      {s && (
        <div className={styles.actions}>
          <button type="button" className="rs-btn" onClick={onCook}>
            <CheckIcon />
            作った
          </button>
        </div>
      )}
    </>
  );
}

// 登録してあるレシピの材料(登録人数分の量。提案の人数とはちがうので、人数をいっしょに出す)
function MasterIngredients({ recipe }: { recipe: RecipeDetail }) {
  return (
    <Section title="材料">
      <p className={styles.sub}>
        {recipe.ingredients.map(ingredientText).join("・")}({formatServings(recipe.servings)}
        人分)
      </p>
    </Section>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className={styles.section}>
      <h2>{title}</h2>
      {children}
    </section>
  );
}

function LoadError({ error, onRetry }: { error: ApiError; onRetry: () => void }) {
  if (error.status === 401) {
    return (
      <div className="rs-message" role="alert">
        <p>ログインの期限が切れました。もう一度ログインしてください。</p>
        <Link href="/login" className="rs-btn">
          ログイン画面へ
        </Link>
      </div>
    );
  }
  // 提案が古くなった(409 SUGGESTION_EXPIRED)・見つからない(404)は、読みなおしても直らない
  const fixed = error.code === "SUGGESTION_EXPIRED" || error.status === 404;
  const text =
    error.code === "SUGGESTION_EXPIRED"
      ? "この提案は古くなりました。もう一度、今日のごはんを出してください。"
      : error.status === 404
        ? "レシピが見つかりませんでした。"
        : error.status === 503
          ? "いまログインの確認ができません。少し待ってから、もう一度お試しください。"
          : "うまくいきませんでした。もう一度お試しください。";
  return (
    <div className="rs-message" role="alert">
      <p>{text}</p>
      {fixed ? (
        <Link href="/items" className="rs-btn rs-btn-sub">
          ストック一覧へ
        </Link>
      ) : (
        <button type="button" className="rs-btn" onClick={onRetry}>
          再読み込み
        </button>
      )}
    </div>
  );
}

// モックの「作った」ボタンのチェックの絵
function CheckIcon() {
  return (
    <svg
      width={17}
      height={17}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}

// モックのタグの絵(調理時間の時計・作り方の炎)。Icon.tsx は #233 でも変えているので、ぶつからないようここに置く
function ClockIcon() {
  return (
    <svg
      width={12}
      height={12}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="10" />
      <path d="M12 6v6l4 2" />
    </svg>
  );
}

function FlameIcon() {
  return (
    <svg
      width={12}
      height={12}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 3q1 4 4 6.5t3 5.5a1 1 0 0 1-14 0 5 5 0 0 1 1-3 1 1 0 0 0 5 0c0-2-1.5-3-1.5-5q0-2 2.5-4" />
    </svg>
  );
}

function ingredientText({ name, quantity_text }: { name: string; quantity_text: string | null }) {
  return quantity_text ? `${name} ${quantity_text}` : name;
}

/** 登録人数(recipes.servings、整数)の表示。2 → 「2」 */
function formatServings(n: number): string {
  return new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 1 }).format(n);
}

/** 提案の作り方のタグ */
const MODE_LABEL: Record<RecipeMode, string> = {
  normal: "制限なしの作り方",
  no_fire: "火を使わない作り方",
  no_cooking_water: "調理の水を使わない作り方",
};

/** recipes.cooking_method の表示(提案なしで開いたときのタグ) */
function methodLabel(method: string): string {
  return method === "非加熱" ? "火を使わない" : method;
}

/**
 * 被災時の表示(画面設計 UI-010。例「電子レンジを使う作り方です。調理の水:0mL」)
 * 調理の水は、提案の1食の量があればそれ、なければ登録人数分の量に人数を付けて出す(人数がまざらないように)
 * 提案の1食の量は人数で割るので小数になることがある → 1mL 単位に丸めて出す
 */
function disasterHint(recipe: RecipeDetail) {
  const method =
    recipe.cooking_method === "電子レンジ"
      ? "電子レンジを使う作り方です。"
      : recipe.cooking_method === "非加熱"
        ? "火を使わない作り方です。"
        : recipe.cooking_method
          ? "火を使う作り方です。"
          : "";
  const s = recipe.suggestion;
  const water =
    s && s.cooking_water_ml !== null
      ? `調理の水：${formatWaterMl(s.cooking_water_ml)}mL`
      : recipe.cooking_water_ml === null
        ? ""
        : s
          ? `調理の水：${formatWaterMl(recipe.cooking_water_ml)}mL(${formatServings(recipe.servings)}人分)`
          : `調理の水：${formatWaterMl(recipe.cooking_water_ml)}mL`;
  return method + water || null;
}

/** 調理の水の mL を整数に丸める(例 166.666… → 167) */
function formatWaterMl(ml: number): string {
  return String(Math.round(ml));
}
