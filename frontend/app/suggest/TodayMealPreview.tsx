"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import {
  formatMealAudience,
  stockAmount,
  todayErrorMessage,
  waterAmount,
  type MealSuggestion,
  type MealWater,
  type TodayMealError,
  type TodayMealResponse,
} from "@/lib/today-meal";
import { generateTodayMeal, todayMealApiError } from "@/lib/today-meal-api";
import { mockTodayPreview, MockTodayMealError } from "@/lib/today-meal.mock";
import { readDraft, saveDraft } from "@/components/onboarding/drafts";
import { OnboardingProgress } from "@/components/onboarding/OnboardingProgress";
import { useOnboarding } from "@/components/onboarding/useOnboarding";
import onboardingStyles from "@/components/onboarding/onboarding.module.css";
import { Button, LoadingStatus } from "@/components/shared-ui/primitives";
import sharedStyles from "@/components/shared-ui/shared-ui.module.css";
import { Icon } from "../items/Icon";
import { UsageNotice } from "@/components/usage/UsageNotice";
import styles from "./today.module.css";

const nutrition = { staple: "主食", protein: "たんぱく源", vegetable: "野菜を添える" };

const mealIconPaths = {
  clock: (
    <>
      <circle cx="12" cy="12" r="10" />
      <path d="M12 6v6l4 2" />
    </>
  ),
  arrow: <path d="M5 12h14m-7-7 7 7-7 7" />,
  refresh: (
    <>
      <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" />
      <path d="M21 3v5h-5" />
      <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" />
      <path d="M8 16H3v5" />
    </>
  ),
};

function MealIcon({ name }: { name: keyof typeof mealIconPaths }) {
  const size = name === "clock" ? 20 : 17;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {mealIconPaths[name]}
    </svg>
  );
}

function recipeHref(suggestion: MealSuggestion) {
  return `/recipes/${suggestion.recipe_id}?suggestion_id=${suggestion.suggestion_id}`;
}

type MealSections = Partial<Record<"reason" | "alternatives" | "water", boolean>>;
type MealDraft = {
  result: TodayMealResponse | null;
  index: number;
  previewOffset: number;
  expanded: MealSections;
  invalidated: boolean;
};

export function TodayMealPreview({ scenario, apiMode }: { scenario?: string; apiMode: boolean }) {
  const guide = useOnboarding(4, apiMode);
  const progress = guide.progress;
  const [result, setResult] = useState<TodayMealResponse | null>(() =>
    apiMode ? null : mockTodayPreview(scenario).previous,
  );
  const [error, setError] = useState<TodayMealError | null>(null);
  const [loading, setLoading] = useState(!apiMode);
  const [attempt, setAttempt] = useState(0);
  const [index, setIndex] = useState(0);
  const [previewOffset, setPreviewOffset] = useState(1);
  const [expanded, setExpanded] = useState<MealSections>({});
  const [invalidated, setInvalidated] = useState(false);
  const identity = guide.identity;
  const [restoredIdentity, setRestoredIdentity] = useState<typeof identity>();
  useEffect(() => {
    if (!identity) return;
    const draft = readDraft<Partial<MealDraft>>(identity, 4);
    setResult(draft?.result ?? null);
    setIndex(draft?.index ?? 0);
    setPreviewOffset(draft?.previewOffset ?? 1);
    setExpanded(draft?.expanded ?? {});
    setInvalidated(draft?.invalidated ?? false);
    setRestoredIdentity(identity);
  }, [identity]);

  useEffect(() => {
    if (identity && identity === restoredIdentity && !loading) {
      saveDraft(identity, 4, {
        result,
        index,
        previewOffset,
        expanded,
        invalidated,
      } satisfies MealDraft);
    }
  }, [identity, restoredIdentity, loading, result, index, previewOffset, expanded, invalidated]);

  function toggleSection(key: keyof MealSections, open: boolean) {
    setExpanded((current) =>
      Boolean(current[key]) === open ? current : { ...current, [key]: open },
    );
  }

  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const dialogTitle = useId();

  const generating = useRef(false);

  useEffect(() => {
    if (apiMode) return;
    let current = true;
    mockTodayPreview(scenario)
      .load()
      .then(
        (data) => {
          if (!current) return;
          setResult(data);
          setIndex(0);
          setLoading(false);
        },
        (failure: unknown) => {
          if (!current) return;
          setError(failure instanceof MockTodayMealError ? failure.code : "network");
          setLoading(false);
        },
      );
    return () => {
      current = false;
    };
  }, [apiMode, attempt, scenario]);

  async function generate() {
    if (generating.current) return;
    generating.current = true;
    dialog.current?.close();
    setLoading(true);
    setError(null);
    try {
      setResult(await generateTodayMeal());
      setIndex(0);
      setExpanded({});
      setInvalidated(false);
    } catch (failure) {
      setError(todayMealApiError(failure));
    } finally {
      generating.current = false;
      setLoading(false);
    }
  }

  const notFound = result?.status === "not_found";
  const showNotFound = notFound && !loading && !error;
  const candidate = result?.suggestions[index];
  const count = result?.suggestions.length ?? 0;
  const preview = count > 1 ? result?.suggestions[(index + previewOffset) % count] : undefined;
  const previewAudience = preview && formatMealAudience(preview.age_group_counts);
  const waterSummary = result && (
    <WaterSummary memberCount={result.member_count} water={result.water} />
  );

  return (
    <div className={styles.page}>
      {progress && (
        <OnboardingProgress
          step={4}
          identity={guide.identity}
          progress={progress}
          onClose={loading ? undefined : guide.dismiss}
        />
      )}
      {showNotFound && !progress ? (
        apiMode ? (
          <button
            type="button"
            className={styles.back}
            onClick={() => {
              setResult(null);
              setIndex(0);
              heading.current?.focus();
            }}
          >
            <Icon name="back" size={16} /> 戻る
          </button>
        ) : (
          <Link href="/suggest" className={styles.back}>
            <Icon name="back" size={16} /> 戻る
          </Link>
        )
      ) : (
        !showNotFound && <p className={styles.kicker}>COOK FROM YOUR STOCK</p>
      )}
      <h1
        ref={heading}
        tabIndex={-1}
        className={progress ? `${onboardingStyles.heading} ${styles.guidedTitle}` : undefined}
      >
        {progress ? (
          <>
            <span>登録した食品で</span>
            <wbr />
            <span>レシピを探そう</span>
          </>
        ) : (
          "今日のごはん"
        )}
      </h1>
      {!showNotFound && (
        <p className={styles.lead}>
          {progress
            ? "登録した食品と家族の条件に合うレシピを探せます。"
            : "期限が近い食品で、家族の一品。"}
        </p>
      )}
      {!apiMode && (
        <p className={styles.note}>表示例です。実際の家庭のストックや条件は使っていません。</p>
      )}
      {progress && invalidated && (
        <p className={styles.notice} role="status">
          条件が変わりました。もう一度レシピを探してください。
        </p>
      )}
      {error && (
        <div className={styles.notice} role="alert">
          <p>{todayErrorMessage(error)}</p>
          {result && <p>前に表示した候補を残しています。</p>}
          {error === "UNAUTHORIZED" ? (
            <Link href="/login" className="rs-btn">
              ログインへ
            </Link>
          ) : error === "ACCOUNT_NOT_INITIALIZED" ? (
            <Link href="/items" className="rs-btn">
              ストック一覧へ
            </Link>
          ) : !apiMode && error !== "FAMILY_NOT_CONFIGURED" && error !== "RECIPE_LIMIT_EXCEEDED" ? (
            <Button
              variant="secondary"
              onClick={() => {
                setError(null);
                setLoading(true);
                setAttempt((value) => value + 1);
              }}
            >
              再読み込み
            </Button>
          ) : null}
        </div>
      )}
      {candidate && (
        <>
          <Candidate
            key={candidate.suggestion_id}
            suggestion={candidate}
            expanded={expanded}
            onToggle={toggleSection}
          />
          {preview && (
            <div className={styles.switch}>
              <Button
                aria-haspopup="dialog"
                disabled={loading}
                onClick={(event) => {
                  const element = dialog.current;
                  if (!element || element.open || loading || generating.current) return;
                  setPreviewOffset(1);
                  event.currentTarget.focus({ preventScroll: true });
                  element.showModal();
                  element.querySelector("button")?.focus({ preventScroll: true });
                  element.scrollTop = 0;
                }}
              >
                <MealIcon name="refresh" /> 別の候補を見る
              </Button>
              <dialog ref={dialog} className={styles.candidateDialog} aria-labelledby={dialogTitle}>
                <h2 id={dialogTitle}>別の候補</h2>
                <div aria-live="polite">
                  <p>
                    {preview.recipe_name}（{preview.cooking_minutes}分）
                  </p>
                  {previewAudience && <p>{previewAudience}</p>}
                </div>
                <div className={styles.dialogActions}>
                  <Button variant="secondary" onClick={() => dialog.current?.close()}>
                    閉じる
                  </Button>
                  <Link
                    href={recipeHref(preview)}
                    className={`${sharedStyles.button} ${sharedStyles.primary}`}
                  >
                    レシピを見る
                  </Link>
                  {count > 2 && (
                    <Button
                      variant="secondary"
                      className={styles.moreCandidates}
                      onClick={() => setPreviewOffset((offset) => (offset % (count - 1)) + 1)}
                    >
                      次の候補を見る
                    </Button>
                  )}
                </div>
              </dialog>
            </div>
          )}
        </>
      )}
      {notFound && (
        <p className={showNotFound ? styles.emptyNotice : styles.notice}>
          {result.message ?? "条件に合う候補が見つかりませんでした。"}
        </p>
      )}
      {notFound ? (
        <div className={styles.waterPanel}>{waterSummary}</div>
      ) : (
        result && (
          <details
            className={styles.fold}
            open={expanded?.water}
            onToggle={(event) => toggleSection("water", event.currentTarget.open)}
          >
            <summary>水の備え</summary>
            {waterSummary}
          </details>
        )
      )}
      {notFound && !progress && (
        <div className={styles.links}>
          <Link href="/items" className={`${sharedStyles.button} ${sharedStyles.secondary}`}>
            ストック一覧を見る
          </Link>
          <Link
            href="/items/new/photo"
            className={`${sharedStyles.button} ${sharedStyles.secondary}`}
          >
            食品を登録
          </Link>
        </div>
      )}
      <div className={styles.loading} data-loading={loading}>
        <LoadingStatus
          variant="prominent"
          message={
            loading
              ? apiMode
                ? "ごはんの候補を探しています…"
                : "ごはんの候補を読み込み中…"
              : undefined
          }
        />
      </div>
      {apiMode && (
        <div className={styles.generate}>
          <Button variant={result ? "secondary" : "primary"} disabled={loading} onClick={generate}>
            {result ? "もう一度レシピを探す" : "レシピを探す"}
          </Button>
          {result && <p className={styles.note}>新しい候補を探すと、提案回数を使います。</p>}
          <UsageNotice kind="recipe" refreshKey={result} />
        </div>
      )}
      {progress && (
        <div className={styles.links}>
          <Link
            href="/items/new/photo"
            aria-disabled={loading || undefined}
            onNavigate={(event) => {
              if (loading || generating.current) event.preventDefault();
            }}
            className={`${sharedStyles.button} ${sharedStyles.secondary}`}
          >
            食品登録へ戻る
          </Link>
          <Button variant="secondary" disabled={loading} onClick={guide.next}>
            案内を終えてストック一覧へ
          </Button>
        </div>
      )}
      <p className={styles.note}>
        アレルギーには対応していません。苦手なものに登録お願いします。
        <br />※ 商品の中の材料までは確認できません。原材料表示を必ず確かめてください。
      </p>
    </div>
  );
}

function Candidate({
  suggestion,
  expanded,
  onToggle,
}: {
  suggestion: MealSuggestion;
  expanded: MealSections;
  onToggle: (key: keyof MealSections, open: boolean) => void;
}) {
  const audience = formatMealAudience(suggestion.age_group_counts);
  return (
    <>
      <article className={styles.meal}>
        <div className={styles.art}>
          <Icon name="pot" size={20} />
        </div>
        <p className={styles.time}>
          <MealIcon name="clock" /> {suggestion.cooking_minutes}分
        </p>
        <h2>{suggestion.recipe_name}</h2>
        {audience && <p className={styles.note}>{audience}</p>}
        {/* UI-010 レシピ詳細へ。その1食の suggestion_id を付ける(API設計 §7-5・#146) */}
        <Link
          href={recipeHref(suggestion)}
          className={`${sharedStyles.button} ${sharedStyles.primary} ${styles.recipeLink}`}
        >
          レシピを見る <MealIcon name="arrow" />
        </Link>
      </article>

      <details
        className={styles.fold}
        open={expanded?.reason}
        onToggle={(event) => onToggle("reason", event.currentTarget.open)}
      >
        <summary>選んだ理由・栄養の目安</summary>
        <div className={styles.detail}>
          <p>{suggestion.reason}</p>
          <ul className={styles.tags} aria-label="栄養と調理条件">
            {suggestion.nutrition_groups.map((group) => (
              <li key={group}>{nutrition[group]}</li>
            ))}
            {suggestion.no_fire && <li>火を使わない</li>}
            {suggestion.no_cooking_water && <li>調理の水を使わない</li>}
          </ul>
          {suggestion.stock_uses.length > 0 && (
            <section>
              <h3>使うストック</h3>
              <ul className={styles.ingredients}>
                {suggestion.stock_uses.map((stock) => (
                  <li key={stock.stock_id}>
                    {stock.stock_name} · {stockAmount(stock.quantity, stock.unit_code)}
                    {stock.calculation_status === "unknown" &&
                      stock.quantity !== null &&
                      "（残りの量・使う量を確認してください）"}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {suggestion.additional_ingredients.length > 0 && (
            <section>
              <h3>追加で用意する食材</h3>
              <ul className={styles.ingredients}>
                {suggestion.additional_ingredients.map(({ name, quantity_text }, index) => (
                  <li key={index}>
                    {name} · {quantity_text ?? "量を確認してください"}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      </details>

      {suggestion.alternatives.length > 0 && (
        <details
          className={styles.fold}
          open={expanded?.alternatives}
          onToggle={(event) => onToggle("alternatives", event.currentTarget.open)}
        >
          <summary>苦手な人向けの代替料理</summary>
          <div className={styles.detail}>
            {suggestion.alternatives.map((alternative, index) => {
              const audience = formatMealAudience(alternative.age_group_counts);
              return (
                <section key={index}>
                  <h3>{alternative.display_reason}</h3>
                  <p>
                    {alternative.recipe_name}
                    {audience && `（${audience}）`}
                  </p>
                  {/* 代わりの料理はレシピだけを見る。「作った」は主の料理から。 */}
                  <Link href={`/recipes/${alternative.recipe_id}`} className={styles.detailLink}>
                    レシピを見る
                  </Link>
                </section>
              );
            })}
          </div>
        </details>
      )}
    </>
  );
}

function WaterSummary({ memberCount, water }: { memberCount: number; water: MealWater }) {
  const available = water.stock_available_ml;
  return (
    <section className={styles.detail}>
      <h2>水の備え（{water.reference_period_days}日分）</h2>
      <dl className={styles.metrics}>
        <div>
          <dt>家族{memberCount}人の水の目安</dt>
          <dd>{waterAmount(water.reference_required_ml)}</dd>
        </div>
        <div>
          <dt>家にある水</dt>
          <dd>
            {available !== null
              ? waterAmount(available)
              : water.calculation_status === "partial"
                ? `確認できた分 ${waterAmount(water.stock_known_ml)}・容量不明あり`
                : "容量不明"}
          </dd>
        </div>
        <div>
          <dt>不足量</dt>
          <dd>{waterAmount(water.shortage_ml)}</dd>
        </div>
      </dl>
      {water.message && <p>{water.message}</p>}
      <p className={styles.note}>
        目安は、0〜2歳を含む家族1人につき1日3 L。飲み水と調理の水を含みます。
        洗浄や湯せんに使う水は別に用意してください。
      </p>
      <p className={styles.note}>
        0〜2歳のお子さま向けのメニューは含まれていません。ミルクや離乳食は別に用意し、
        ミルクの量や作り方は商品の表示を確認してください。
      </p>
    </section>
  );
}
