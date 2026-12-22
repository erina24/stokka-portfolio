"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  formatAmount,
  requestShoppingList,
  shoppingErrorMessage,
  stockUnknownReason,
  summarizeShoppingList,
  type ShoppingAction,
  type ShoppingDays,
  type ShoppingErrorCode,
  type ShoppingList,
} from "@/lib/shopping-list";
import { shoppingListApi } from "@/lib/shopping-list-api";
import { Button, CategoryIllustration, LoadingStatus } from "@/components/shared-ui/primitives";
import sharedStyles from "@/components/shared-ui/shared-ui.module.css";
import { Icon } from "../items/Icon";
import { mockShoppingList } from "@/lib/shopping-list.mock";
import styles from "./shopping-list.module.css";

const dateFormat = new Intl.DateTimeFormat("ja-JP", {
  dateStyle: "short",
  timeStyle: "short",
  hourCycle: "h23",
  timeZone: "Asia/Tokyo",
});

const stockSnapshotNote = "家にある量は、記載の計算日時時点のものです。";

const confirmSavedLabel = "保存済みリストを確認する";

function needsConfirmation(error?: ShoppingErrorCode) {
  return error === "network" || error === "INTERNAL_SERVER_ERROR";
}

// Calculation groups and the shared illustration categories have separate codes.
const groupIllustrations = new Map([
  ["water", "drinks"],
  ["staple", "staple"],
  ["main_dish", "fish"],
  ["side_dish", "vegetable"],
]);

function ShortageCard({ item }: { item: ShoppingList["items"][number] }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const shortage = formatAmount(item.shortage_amount, item.amount_unit, "要確認");
  const label =
    item.shortage_amount === null
      ? "量を確認"
      : item.shortage_amount === 0
        ? "足りています"
        : `あと${shortage}不足`;
  const category = groupIllustrations.get(item.stockpile_group_code);
  const name = item.stockpile_group_code === "water" ? "水・飲み物" : item.stockpile_group_name;
  return (
    <li>
      <button
        type="button"
        className={styles.item}
        aria-haspopup="dialog"
        onClick={(event) => {
          event.currentTarget.focus();
          dialog.current?.showModal();
        }}
      >
        {item.stockpile_group_code === "ready_to_eat" ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            className={sharedStyles.illustration}
            src="/recommended-stock/dry-bread.svg"
            width={64}
            height={56}
            alt=""
          />
        ) : (
          <CategoryIllustration category={category} />
        )}
        <span className={styles.copy}>
          <b>{name}</b>
          <strong className={styles.shortage} data-enough={item.shortage_amount === 0}>
            {label}
          </strong>
          <small>目安・家にある数を見る</small>
        </span>
        <Icon name="chevronRight" size={20} />
      </button>
      <dialog ref={dialog} className={styles.detail} aria-labelledby={title}>
        <h2 id={title}>{item.stockpile_group_name}の備え</h2>
        <dl className={styles.metrics}>
          <div>
            <dt>備蓄の目安</dt>
            <dd>{formatAmount(item.required_amount, item.amount_unit, "要確認")}</dd>
          </div>
          <div>
            <dt>計算時に家にあった量</dt>
            <dd>{formatAmount(item.stock_amount, item.amount_unit, "量が不明")}</dd>
          </div>
          <div>
            <dt>不足量</dt>
            <dd>{shortage}</dd>
          </div>
        </dl>
        <p>{stockSnapshotNote}</p>
        {item.stock_unknown_reasons.length > 0 && (
          <ul className={styles.reasons}>
            {item.stock_unknown_reasons.map((reason) => (
              <li key={reason}>{stockUnknownReason(reason)}</li>
            ))}
          </ul>
        )}
        <form method="dialog">
          <Button type="submit">閉じる</Button>
        </form>
      </dialog>
    </li>
  );
}

function ShoppingResult({ result }: { result: ShoppingList }) {
  const summary = summarizeShoppingList(result);
  return (
    <>
      <p className={styles.household}>
        家族{result.member_count}人 · {result.days}日分
        {result.status === "saved" && (
          <>
            {" · 計算日時 "}
            <time dateTime={result.calculated_at} title="日本時間">
              {dateFormat.format(new Date(result.calculated_at))}
            </time>
          </>
        )}
      </p>
      {result.status === "not_created" ? (
        <section className={styles.notice}>
          <h2>お買い物リストは未作成です</h2>
        </section>
      ) : (
        <section aria-label={summary === "short" ? "買い足したいもの" : "備蓄の確認結果"}>
          {summary === "check" && (
            <p className={styles.notice}>
              確認できた範囲での結果です。量や分類の確認が必要な備蓄があります。
            </p>
          )}
          {summary === "empty" && (
            <p className={styles.notice}>備蓄グループの結果を取得できませんでした。</p>
          )}
          <ul className={styles.items}>
            {result.items.map((item) => (
              <ShortageCard key={item.stockpile_group_code} item={item} />
            ))}
          </ul>
          {summary === "enough" && <p className={styles.notice}>不足はありません。</p>}
          {result.unclassified_stocks.length > 0 && (
            <div className={styles.notice}>
              <h3>分類の確認が必要な在庫</h3>
              <ul className={styles.reasons}>
                {result.unclassified_stocks.map((stock) => (
                  <li key={stock.stock_id}>{stock.stock_name}</li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}
    </>
  );
}

export function ShoppingListPreview({
  scenario,
  apiMode = false,
}: {
  scenario?: string;
  apiMode?: boolean;
}) {
  const [preview] = useState(() => (apiMode ? null : mockShoppingList(scenario)));
  const source = preview ?? shoppingListApi;
  const [days, setDays] = useState<ShoppingDays>(3);
  const [pending, setPending] = useState<ShoppingAction | null>("get");
  const [state, setState] = useState<Awaited<ReturnType<typeof requestShoppingList>>>({
    result: preview?.previous,
    error: undefined,
  });
  const [failedAction, setFailedAction] = useState<ShoppingAction | null>(null);
  const cached = useRef(new Map<ShoppingDays, ShoppingList>());
  const sequence = useRef(0);
  const activeAction = useRef<ShoppingAction | null>(null);
  const awaitingRead = useRef(new Set<ShoppingDays>());

  const run = useCallback(
    async (period: ShoppingDays, action: ShoppingAction) => {
      if (activeAction.current === "calculate") return;
      if (action === "calculate") {
        if (
          activeAction.current ||
          !cached.current.get(period)?.can_recalculate ||
          awaitingRead.current.has(period)
        )
          return;
      }
      activeAction.current = action;
      const request = ++sequence.current;
      const previous = cached.current.get(period) ?? preview?.previous;
      setDays(period);
      setPending(action);
      setState({ result: previous?.days === period ? previous : undefined, error: undefined });
      const next = await requestShoppingList(source, period, action, previous);
      if (sequence.current !== request) return;
      if (next.result && (!next.error || next.error === "PAID_FEATURE_REQUIRED")) {
        cached.current.set(period, next.result);
      }
      if (action === "calculate" && needsConfirmation(next.error)) {
        awaitingRead.current.add(period);
      }
      if (action === "get" && !next.error) awaitingRead.current.delete(period);
      setFailedAction(next.error ? action : null);
      setState(next);
      setPending(null);
      activeAction.current = null;
    },
    [source, preview],
  );

  useEffect(() => {
    void run(3, "get");
    return () => {
      sequence.current++;
      activeAction.current = null;
    };
  }, [run]);

  const { result, error } = state;
  const needsRead = awaitingRead.current.has(days);
  const showConfirmation = needsConfirmation(error) || (needsRead && !error);
  return (
    <div className={styles.preview}>
      <Link href="/items" className={styles.back} aria-label="備蓄一覧へ戻る">
        <Icon name="back" size={16} /> 戻る
      </Link>
      <h1>
        <Icon name="basket" size={19} /> お買い物リスト
      </h1>
      <p className={styles.lead}>足りないものから、買い足そう。</p>
      {!apiMode && (
        <p className={styles.sample}>
          表示プレビューです。リストの作成や更新もサンプルデータで確認できます。
        </p>
      )}
      <fieldset className={styles.period} aria-label="対象日数" disabled={pending === "calculate"}>
        {([3, 7] as const).map((period) => (
          <button
            key={period}
            type="button"
            className={styles.chip}
            aria-pressed={days === period}
            onClick={() => {
              if (days !== period) void run(period, "get");
            }}
          >
            {period}日分
          </button>
        ))}
      </fieldset>
      <div className={styles.loading} data-pending={pending !== null}>
        <LoadingStatus
          variant="prominent"
          message={
            pending === "get"
              ? "保存済みのリストを確認しています"
              : pending === "calculate"
                ? result?.status === "not_created"
                  ? "リストを作っています…"
                  : "リストを更新しています…"
                : undefined
          }
        />
      </div>
      {error && (
        <div className={styles.notice} role="alert">
          <h2>
            {error === "FAMILY_NOT_CONFIGURED"
              ? "家族の人数を登録してください"
              : failedAction === "get"
                ? "お買い物リストを読み込めませんでした"
                : "お買い物リストを更新できませんでした"}
          </h2>
          <p>{shoppingErrorMessage(error)}</p>
          {error === "FAMILY_NOT_CONFIGURED" && <Link href="/family">家族の条件へ</Link>}
          {error === "UNAUTHORIZED" && <Link href="/login">ログイン画面へ</Link>}
          {result?.status === "saved" && <p>前回取得した保存済みの結果を表示しています。</p>}
        </div>
      )}
      {needsRead && showConfirmation && (
        <p className={styles.notice}>
          更新結果は不明です。「{confirmSavedLabel}」で保存結果を確認してください。
        </p>
      )}
      {showConfirmation && (
        <div className={styles.actions}>
          <Button disabled={pending !== null} onClick={() => void run(days, "get")}>
            {confirmSavedLabel}
          </Button>
        </div>
      )}
      {result && <ShoppingResult result={result} />}
      {result && !result.can_recalculate && error !== "PAID_FEATURE_REQUIRED" && (
        <p className={styles.notice}>{shoppingErrorMessage("PAID_FEATURE_REQUIRED")}</p>
      )}
      <div className={styles.actions}>
        {result && (
          <Button
            disabled={
              pending !== null ||
              !result.can_recalculate ||
              needsRead ||
              error === "PAID_FEATURE_REQUIRED"
            }
            onClick={() => void run(days, "calculate")}
          >
            {result.status === "saved" && (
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
                <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" />
                <path d="M21 3v5h-5" />
                <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" />
                <path d="M8 16H3v5" />
              </svg>
            )}
            {result.status === "not_created" ? "リストを作る" : "リストを更新する"}
          </Button>
        )}
      </div>
      {result?.status === "saved" && (
        <details className={styles.guide}>
          <summary>備蓄の目安について</summary>
          <p>{stockSnapshotNote}量を確認できない場合は、各カードの詳細をご確認ください。</p>
          <Link href="/sources">出典を見る</Link>
        </details>
      )}
    </div>
  );
}
