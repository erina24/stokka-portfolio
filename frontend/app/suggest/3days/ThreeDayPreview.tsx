"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import {
  babyStockMessage,
  formatMealAudience,
  loadPlan,
  mealDays,
  mealModes,
  mealRows,
  mealTimes,
  planRecipeHref,
  threeDayErrorMessage,
  type AgeGroupCounts,
  type MealMode,
  type ThreeDayPlan,
} from "@/lib/three-day-meal";
import { generateThreeDayPlan } from "@/lib/three-day-meal-api";
import { mockThreeDayPreview } from "@/lib/three-day-meal.mock";
import { stockAmount, waterAmount } from "@/lib/today-meal";
import { FALLBACK_OPTIONS, labelOf } from "@/lib/stock/options";
import { Button, LoadingStatus } from "@/components/shared-ui/primitives";
import sharedStyles from "@/components/shared-ui/shared-ui.module.css";
import { Icon } from "../../items/Icon";
import { UsageNotice } from "@/components/usage/UsageNotice";
import styles from "./three-days.module.css";

const mealTimeIcons = {
  breakfast: {
    label: "朝食",
    path: "M3 20h18M2 16h20M7 16a5 5 0 0 1 10 0M12 2v3M4.9 7.9 7 10m12.1-2.1L17 10",
  },
  lunch: {
    label: "昼食",
    path: "M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0Z",
  },
  dinner: { label: "夕食", path: "M20.9 13.4A9 9 0 0 1 10.6 3.1a9 9 0 1 0 10.3 10.3Z" },
};

function MealTimeBadge({ time }: { time: keyof typeof mealTimes }) {
  const { label, path } = mealTimeIcons[time];
  return (
    <span className={styles.time} role="img" aria-label={label}>
      <svg
        width="16"
        height="16"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.65"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        focusable="false"
      >
        <path d={path} />
      </svg>
    </span>
  );
}

function MealAudience({ counts }: { counts: AgeGroupCounts }) {
  const audience = formatMealAudience(counts);
  return audience ? <small>{audience}</small> : null;
}

function PrintControls() {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();

  return (
    <div className={styles.controls}>
      <Button
        className={styles.printButton}
        aria-haspopup="dialog"
        onClick={(event) => {
          if (!dialog.current || dialog.current.open) return;
          event.currentTarget.focus({ preventScroll: true });
          dialog.current.showModal();
          dialog.current.querySelector("button")?.focus();
        }}
      >
        <svg
          width="17"
          height="17"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.65"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          focusable="false"
        >
          <path d="M6 9V3h12v6M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M6 14h12v8H6zM6 12h.01" />
        </svg>
        印刷・PDFで残す
      </Button>
      <p>印刷しておくと、電波がないときにも確認できます。</p>
      <dialog ref={dialog} className={sharedStyles.dialog} aria-labelledby={title}>
        <h2 id={title}>災害時のメニューを保存</h2>
        <p>表示中の災害時のメニューを印刷します。</p>
        <div className={sharedStyles.dialogActions}>
          <Button variant="secondary" onClick={() => dialog.current?.close()}>
            戻る
          </Button>
          <Button
            onClick={() => {
              if (!dialog.current?.open) return;
              dialog.current.close();
              window.print();
            }}
          >
            印刷画面を開く
          </Button>
        </div>
      </dialog>
    </div>
  );
}

function PlanDetails({ plan, apiMode }: { plan: ThreeDayPlan; apiMode: boolean }) {
  const { water } = plan;
  const babyMessage = babyStockMessage(plan.baby_stocks);
  const section = useRef<HTMLDivElement>(null);
  const mealSlots = Object.keys(mealTimes) as (keyof typeof mealTimes)[];
  const rows = mealRows(plan);

  useEffect(() => {
    let closed: HTMLDetailsElement[] | undefined;
    function expandForPrint() {
      if (closed || !section.current) return;
      closed = [...section.current.querySelectorAll<HTMLDetailsElement>("details:not([open])")];
      for (const day of closed) day.open = true;
    }
    function restoreAfterPrint() {
      for (const day of closed ?? []) day.open = false;
      closed = undefined;
    }
    window.addEventListener("beforeprint", expandForPrint);
    window.addEventListener("afterprint", restoreAfterPrint);
    return () => {
      window.removeEventListener("beforeprint", expandForPrint);
      window.removeEventListener("afterprint", restoreAfterPrint);
    };
  }, []);

  return (
    <div className={styles.details} ref={section}>
      <section className={styles.summary} aria-labelledby="three-schedule">
        <h2 id="three-schedule">
          3日分 · {plan.planned_meals} / {plan.requested_meals} 食
        </h2>
        <p>
          {mealModes[plan.mode]} · 家族{plan.member_count}人
        </p>
        {plan.status === "partial" && <p>組めなかった食事の枠に理由を表示しています。</p>}
        {plan.status === "not_found" && <p>条件に合う献立が見つかりませんでした。</p>}
        {plan.message && <p>{plan.message}</p>}
      </section>
      {mealDays.map((day, column) => (
        <details key={day} className={styles.day} open={day === 1}>
          <summary>
            {day}日目<span>朝・昼・晩</span>
          </summary>
          <ul className={styles.meals}>
            {rows.map((row, index) => {
              const { meal, reason } = row[column];
              const time = mealSlots[index];
              return (
                <li key={time}>
                  {meal ? (
                    <>
                      {apiMode ? (
                        <Link
                          className={styles.meal}
                          href={planRecipeHref(meal.recipe_id, meal.suggestion_id)}
                          prefetch={false}
                        >
                          <MealTimeBadge time={time} />
                          <span>
                            <strong>{meal.recipe_name}</strong>
                            <MealAudience counts={meal.age_group_counts} />
                          </span>
                          <span className={styles.mealArrow}>
                            <Icon name="chevronRight" size={19} />
                          </span>
                        </Link>
                      ) : (
                        <div className={styles.meal}>
                          <MealTimeBadge time={time} />
                          <span>
                            <strong>{meal.recipe_name}</strong>
                            <MealAudience counts={meal.age_group_counts} />
                          </span>
                        </div>
                      )}
                      {meal.alternatives.map((alternative, position) => (
                        <p className={styles.alternative} key={position}>
                          <span>{alternative.display_reason}：</span>
                          {apiMode ? (
                            <Link href={planRecipeHref(alternative.recipe_id)} prefetch={false}>
                              {alternative.recipe_name}
                            </Link>
                          ) : (
                            alternative.recipe_name
                          )}
                          <MealAudience counts={alternative.age_group_counts} />
                        </p>
                      ))}
                    </>
                  ) : (
                    <div className={styles.meal}>
                      <MealTimeBadge time={time} />
                      <span>{reason}</span>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </details>
      ))}

      <section className={styles.water} aria-labelledby="three-water">
        <h2 id="three-water">
          <svg
            width="20"
            height="20"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.65"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            focusable="false"
          >
            <path d="M7 16.3c2.2 0 4-1.83 4-4.05 0-1.16-.57-2.26-1.71-3.19S7.29 6.75 7 5.3c-.29 1.45-1.14 2.84-2.29 3.76S3 11.1 3 12.25c0 2.22 1.8 4.05 4 4.05z" />
            <path d="M12.56 6.6A10.97 10.97 0 0 0 14 3.02c.5 2.5 2 4.9 4 6.5s3 3.5 3 5.5a6.98 6.98 0 0 1-11.91 4.97" />
          </svg>
          水の目安
        </h2>
        <p>
          家族{plan.member_count}人 × {water.reference_period_days}日分：
          <strong>{waterAmount(water.reference_required_ml)}</strong>
        </p>
        <p className={styles.note}>飲料水・調理用を合わせ、1人1日3 Lで計算する目安です。</p>
        <details className={styles.waterBreakdown}>
          <summary>水の量・内訳を確認</summary>
          <div className={styles.foldBody}>
            <dl>
              <div>
                <dt>水の目安</dt>
                <dd>{waterAmount(water.reference_required_ml)}</dd>
              </div>
              <div>
                <dt>家にある水</dt>
                <dd>{waterAmount(water.stock_available_ml)}</dd>
              </div>
              {water.stock_available_ml === null && (
                <div>
                  <dt>家にある水で確認できた分</dt>
                  <dd>{waterAmount(water.stock_known_ml)}</dd>
                </div>
              )}
              <div>
                <dt>不足量</dt>
                <dd>{waterAmount(water.shortage_ml)}</dd>
              </div>
              <div>
                <dt>調理に使う水（内訳）</dt>
                <dd>{waterAmount(water.cooking_required_ml)}</dd>
              </div>
              {water.cooking_required_ml === null && (
                <div>
                  <dt>調理水で確認できた分</dt>
                  <dd>{waterAmount(water.cooking_known_ml)}</dd>
                </div>
              )}
            </dl>
            <p>{water.message}</p>
            <p>
              目安は0〜2歳を含む家族1人につき1日3
              Lです。飲み水と調理の水を含みます。洗浄や湯せんに使う水は別に用意してください。
            </p>
          </div>
        </details>
      </section>

      <section className={styles.panel}>
        <h2>使うストック</h2>
        {plan.stock_usage_totals.length ? (
          <ul>
            {plan.stock_usage_totals.map((stock) => (
              <li key={stock.stock_id}>
                {stock.stock_name}
                {stock.expires_on && `（期限 ${stock.expires_on}）`} ·{" "}
                {stockAmount(stock.quantity, stock.unit_code)}
              </li>
            ))}
          </ul>
        ) : (
          <p>使うストックの情報はありません。</p>
        )}
        {plan.shortages.length > 0 && (
          <>
            <h3>不足・確認が必要なもの</h3>
            <ul>
              {plan.shortages.map((item, index) => (
                <li key={index}>{item.message}</li>
              ))}
            </ul>
          </>
        )}
      </section>

      <PrintControls />
      <details className={styles.advice}>
        <summary>災害時の注意</summary>
        <div className={styles.foldBody}>
          <section className={styles.adviceSection}>
            <h3>ミルク・離乳食</h3>
            {babyMessage ? (
              <p>{babyMessage}</p>
            ) : (
              <ul>
                {plan.baby_stocks?.map((item, index) => (
                  <li key={index}>
                    {labelOf(FALLBACK_OPTIONS.minor_categories, item.subcategory_code)} ·{" "}
                    {stockAmount(item.quantity, item.unit_code)}
                  </li>
                ))}
              </ul>
            )}
            {plan.baby_stocks !== null && (
              <>
                <p>
                  0〜2歳のお子さま向けのメニューは含まれていません。お子さま用のストックを使った場合は、ストック一覧から残量を更新してください。
                </p>
                <p>ミルクの量や作り方は、商品の表示を確認してください。</p>
              </>
            )}
          </section>
          <section className={styles.adviceSection}>
            <h3>停電したとき</h3>
            <p>
              冷蔵庫・冷凍庫の開け閉めは、なるべく少なくしてください。安全を確認できた食品は、いたみやすいものから使いましょう。安全かわからない食品は、食べずに処分してください。
            </p>
            <p>電子レンジは「火を使わない」に含めません。</p>
          </section>
        </div>
      </details>
      {(water.stock_available_ml === null || water.cooking_required_ml === null) && (
        <div className={styles.waterNotice}>
          {water.stock_available_ml === null && (
            <p>一部の水の容量が不明です。ストックの内容量を確認してください。</p>
          )}
          {water.cooking_required_ml === null && <p>調理に使う水の量を確認してください。</p>}
        </div>
      )}
    </div>
  );
}

export function ThreeDayPreview({
  scenario,
  apiMode = false,
}: {
  scenario?: string;
  apiMode?: boolean;
}) {
  const [preview] = useState(() => (apiMode ? null : mockThreeDayPreview(scenario)));
  const [mode, setMode] = useState<MealMode>("normal");
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{
    result?: ThreeDayPlan;
    error?: Awaited<ReturnType<typeof loadPlan>>["error"];
  }>({ result: preview?.previous });
  const [pending, setPending] = useState(!apiMode);
  const generating = useRef(false);

  useEffect(() => {
    if (!preview) return;
    let active = true;
    void loadPlan(preview.load, mode).then((next) => {
      if (!active) return;
      setState((previous) => ({ ...next, result: next.result ?? previous.result }));
      setPending(false);
    });
    return () => {
      active = false;
    };
  }, [preview, mode, attempt]);

  async function generate() {
    if (generating.current) return;
    generating.current = true;
    setPending(true);
    try {
      const next = await loadPlan(generateThreeDayPlan, mode, state.result);
      setState(next);
    } finally {
      generating.current = false;
      setPending(false);
    }
  }

  return (
    <div className={styles.preview}>
      <Link href="/items" className={styles.back} aria-label="ストック一覧へ戻る">
        <Icon name="back" size={16} /> 戻る
      </Link>
      <h1>災害時のメニュー</h1>
      <p className={styles.lead}>家族のために、食事の備えを。</p>
      <p className={styles.duration}>3日分</p>
      {!apiMode && (
        <p className="rs-lead">表示プレビューです。固定の献立サンプルを表示しています。</p>
      )}
      <fieldset className={styles.modes} aria-label="調理モード" disabled={apiMode && pending}>
        {(Object.entries(mealModes) as [MealMode, string][]).map(([key, label]) => (
          <button
            className={styles.chip}
            type="button"
            key={key}
            aria-pressed={mode === key}
            onClick={() => {
              if (mode === key || generating.current) return;
              if (preview) setPending(true);
              setMode(key);
            }}
          >
            {label}
          </button>
        ))}
      </fieldset>
      {apiMode && (
        <div className={styles.controls}>
          <Button disabled={pending} onClick={() => void generate()}>
            3日分のメニューを探す
          </Button>
          <UsageNotice kind="recipe" refreshKey={state.result} />
          {state.result && (
            <p className={styles.note}>
              同じ調理モードで新しい献立を作成すると、前の献立から「作った」を登録できなくなります。
            </p>
          )}
          {state.result && state.result.mode !== mode && (
            <p>表示中の献立は「{mealModes[state.result.mode]}」で作成した結果です。</p>
          )}
        </div>
      )}
      <div className={styles.loading} data-pending={pending}>
        <LoadingStatus
          variant="prominent"
          message={pending ? (apiMode ? "献立を探しています…" : "読み込み中…") : undefined}
        />
      </div>
      {!pending && state.error && (
        <div className={styles.controls}>
          <p className={styles.error} role="alert">
            {threeDayErrorMessage(state.error)} {state.result && "前回の表示結果を表示しています。"}
          </p>
          {!apiMode && (
            <Button
              variant="secondary"
              onClick={() => {
                setPending(true);
                setAttempt((value) => value + 1);
              }}
            >
              もう一度表示する
            </Button>
          )}
        </div>
      )}
      {state.result && (
        <>
          <PlanDetails plan={state.result} apiMode={apiMode} />
          <div className={styles.controls}>
            {apiMode || process.env.NODE_ENV === "development" ? (
              <Link
                href="/shopping-list"
                className={`${sharedStyles.button} ${sharedStyles.secondary} ${styles.listLink}`}
              >
                お買い物リストを見る
              </Link>
            ) : (
              <p>買い物リストは準備中です。</p>
            )}
            {!apiMode && <p>レシピ詳細・「作った」は準備中です。</p>}
          </div>
        </>
      )}
    </div>
  );
}
