"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CategoryIllustration } from "@/components/shared-ui/primitives";
import { ApiError, STOCK_API_MODE, stockApi } from "@/lib/stock/api";
import {
  countExpiryAlerts,
  expiryBadge,
  formatExpiry,
  isUsedUp,
  todayInTokyo,
} from "@/lib/stock/expiry";
import { getFamilySize } from "@/lib/stock/family";
import { FALLBACK_OPTIONS, REMAINING_LABELS, labelOf } from "@/lib/stock/options";
import { collectTags, filterByTag, tagsOf } from "@/lib/stock/tags";
import type { Stock, StockOptions } from "@/lib/stock/types";
import { Icon } from "./Icon";
import styles from "./stock-list.module.css";

// UI-005 ストック一覧(見た目は 12/12 の最新モック「ストック一覧」)
export default function StockListPage() {
  const [items, setItems] = useState<Stock[] | null>(null);
  const [options, setOptions] = useState<StockOptions>(FALLBACK_OPTIONS);
  const [error, setError] = useState<ApiError | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [familySize, setFamilySize] = useState<number | null>(null);
  const [filter, setFilter] = useState<FilterKey>("all");
  // 用途タグでしぼる(#134)。null = しぼらない。見る・しぼるのは無料でもできる(12/5 決定)
  const [tagFilter, setTagFilter] = useState<string | null>(null);

  const load = useCallback(async () => {
    setItems(null);
    setError(null);
    try {
      const [stocks, opts] = await Promise.all([
        stockApi.listStocks(),
        stockApi.getStockOptions().catch(() => FALLBACK_OPTIONS),
      ]);
      setItems(stocks);
      setOptions(opts);
      // 家族の人数は取れなくても一覧は出す(備蓄状況に「未登録」と出る)
      void getFamilySize().then(setFamilySize);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "UNKNOWN", ""));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // ① 登録画面から戻ってきたとき(/items?saved=1)に「保存しました」、
  // 「作った」で減らしたとき(/items?cooked=1)に「ストックを減らしました」、
  // 修正画面で削除したとき(/items?deleted=1)に「削除しました」を出す(見たら URL から消す)
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const message =
      params.get("saved") === "1"
        ? "保存しました"
        : params.get("cooked") === "1"
          ? "ストックを減らしました"
          : params.get("deleted") === "1"
            ? "削除しました"
            : null;
    if (!message) return;
    setToast(message);
    window.history.replaceState(null, "", "/items");
  }, []);

  // ② 出ているあいだは、3秒で消すタイマーを動かす
  // (①と分けておくと、開発用の動かし方で処理が2回動いても、タイマーが消えずに残らない・#166 と同じ)
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 3000);
    return () => clearTimeout(timer);
  }, [toast]);

  const today = todayInTokyo();
  const byCategory =
    items === null || filter === "all"
      ? (items ?? [])
      : items.filter((item) => item.category_major_code === filter);
  const tagNames = collectTags(items ?? []);
  // 選んでいたタグが一覧からなくなったときは、しぼらない
  const activeTag = tagFilter !== null && tagNames.includes(tagFilter) ? tagFilter : null;
  const shown = filterByTag(byCategory, activeTag);

  return (
    <div className={styles.page}>
      <h1 className={styles.heading}>ストック一覧</h1>
      <p className={styles.lead}>期限が近い順に並んでいます。</p>

      {error ? (
        <div className="rs-message" role="alert">
          {error.status === 401 ? (
            // ログインの期限切れ:読み込みなおしても直らないので、ログイン画面へ(PR #65 再レビュー④)
            <>
              <p>ログインの期限が切れました。もう一度ログインしてください。</p>
              <Link href="/login" className="rs-btn">
                ログイン画面へ
              </Link>
            </>
          ) : (
            <>
              <p>
                {error.status === 503
                  ? "いまログインの確認ができません。少し待ってから、もう一度お試しください。"
                  : "うまくいきませんでした。もう一度お試しください。"}
              </p>
              <button type="button" className="rs-btn" onClick={() => void load()}>
                再読み込み
              </button>
            </>
          )}
        </div>
      ) : items === null ? (
        <p className="rs-loading" aria-live="polite">
          読みこみ中…
        </p>
      ) : (
        <>
          <StockStatus items={items} familySize={familySize} today={today} />
          <div className={styles.chips} role="group" aria-label="分類でしぼる">
            {FILTERS.map(([key, label, icon]) => (
              <button
                key={key}
                type="button"
                className={styles.chip}
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
              >
                {icon && <Icon name={icon} size={11} />}
                {label}
              </button>
            ))}
          </div>
          {tagNames.length > 0 && (
            <div
              className={`${styles.chips} ${styles.tagChips}`}
              role="group"
              aria-label="タグでしぼる"
            >
              {tagNames.map((name) => (
                <button
                  key={name}
                  type="button"
                  className={styles.chip}
                  aria-pressed={activeTag === name}
                  onClick={() => setTagFilter(activeTag === name ? null : name)}
                >
                  #{name}
                </button>
              ))}
            </div>
          )}
          {items.length === 0 ? (
            <div className={styles.empty}>
              <Icon name="package" size={42} />
              <p>
                まだ登録した食品がありません。
                <br />
                「食品を登録」から登録できます。
              </p>
            </div>
          ) : shown.length === 0 ? (
            <div className={styles.empty}>
              <Icon name="package" size={42} />
              <p>表示できる食品がありません。</p>
            </div>
          ) : (
            <ul className={styles.list} aria-label={`ストック ${shown.length}件`}>
              {shown.map((item) => (
                <StockRow key={item.id} item={item} options={options} today={today} />
              ))}
            </ul>
          )}
        </>
      )}

      {!error && items !== null && (
        <div className={styles.actions}>
          {/* 下タブの「登録」と同じ行き先(API につないだときは写真・食品から選ぶ・手入力を選ぶ画面) */}
          <Link
            href={STOCK_API_MODE === "api" ? "/items/new/photo" : "/items/new"}
            className="rs-btn"
          >
            <Icon name="plus" size={17} />
            食品を登録
          </Link>
          {STOCK_API_MODE === "api" ? (
            <Link href="/suggest" className="rs-btn rs-btn-sub">
              今日のごはんを探す
            </Link>
          ) : (
            <button type="button" className="rs-btn rs-btn-sub" disabled title="準備中">
              今日のごはんを探す
            </button>
          )}
        </div>
      )}

      {toast && (
        <div className="rs-toast" role="status">
          {toast}
        </div>
      )}
    </div>
  );
}

// 分類のボタン(最新モックのストック一覧と同じ4つ。「おかず」はレトルト・ルゥ)
const FILTERS = [
  ["all", "すべて", null],
  ["fish", "魚", "fish"],
  ["staple", "主食", "bowl"],
  ["retort", "おかず", "package"],
] as const;
type FilterKey = (typeof FILTERS)[number][0];

// 何日分の備えを目安にするか(要件の「3日分」)
const STOCK_DAYS = 3;

// 備蓄状況(最新モック)。期限切れ・期限が近い数は、期限なしと数量0・なくなったストックを数えない
function StockStatus({
  items,
  familySize,
  today,
}: {
  items: Stock[];
  familySize: number | null;
  today: string;
}) {
  const available = items.filter((item) => !isUsedUp(item)).length;
  const alerts = countExpiryAlerts(items, today);
  const shoppingReady =
    process.env.NODE_ENV === "development" || process.env.NEXT_PUBLIC_STOCK_API === "api";
  const link = (
    <>
      <Icon name="basket" size={14} />
      お買い物リストを見る
    </>
  );
  return (
    <section className={styles.status} aria-label="備蓄状況">
      <div className={styles.statusHead}>
        <h2>備蓄状況</h2>
        <span className={styles.context}>
          {familySize ? `家族${familySize}人` : "家族 未登録"} · {STOCK_DAYS}日分
        </span>
      </div>
      <p className={styles.counts}>
        登録 <strong>{items.length}</strong>件 ／ 家にある <strong>{available}</strong>件
      </p>
      {/* アプリの中の期限のお知らせ(11/30 決定)。モックにはないが、あるときだけ出す */}
      {alerts.expired + alerts.soon > 0 && (
        <p className={styles.alert}>
          期限切れ {alerts.expired}個 · 期限が近い物 {alerts.soon}個
        </p>
      )}
      {shoppingReady ? (
        <Link href="/shopping-list" className={styles.statusLink}>
          {link}
        </Link>
      ) : (
        <button type="button" className={styles.statusLink} disabled title="準備中">
          {link}
        </button>
      )}
    </section>
  );
}

// 期限のバッジ(最新モックと同じ)。数量0・なくなった・期限なしは出さない
const BADGE_LABEL = { expired: "期限切れ", today: "今日まで", soon: "1か月以内" } as const;

function StockRow({ item, options, today }: { item: Stock; options: StockOptions; today: string }) {
  const kind = isUsedUp(item) ? null : expiryBadge(item.expires_on, today);
  const badge = kind === "soon" && item.expires_on === today ? "today" : kind;
  const amount =
    item.quantity_type === "bulk"
      ? item.remaining_level
        ? REMAINING_LABELS[item.remaining_level]
        : "―"
      : `残り ${item.quantity ?? 0}${labelOf(options.units, item.unit_code) ?? ""}`;
  const storage = labelOf(options.storage_locations, item.storage_location_code) ?? "未登録";
  const tags = tagsOf(item);
  // 期限なし(数量0・なくなったストック)は「期限なし」
  const expiry =
    (item.expiry_type === "estimated" && item.expires_on ? "食べきり目安：" : "") +
    formatExpiry(item.expires_on, item.expiry_precision);

  // 行を押すと「食品を修正」を開く
  return (
    <li>
      <Link href={`/items/${item.id}`} className={`${styles.card} ${badge ? styles.soon : ""}`}>
        <span className={styles.art}>
          <CategoryIllustration category={item.category_major_code} />
        </span>
        <span className={styles.info}>
          <span className={styles.title}>
            <b className={styles.name}>{item.name}</b>
            <span className={styles.amount}>{amount}</span>
          </span>
          <span className={styles.expiry}>
            <span>{expiry}</span>
            {badge && (
              <span className={`${styles.badge} ${badge === "expired" ? styles.expired : ""}`}>
                {BADGE_LABEL[badge]}
              </span>
            )}
          </span>
          <span className={styles.footer}>
            <span>{storage}</span>
            {tags.length > 0 && (
              <span className={styles.tags} aria-label="タグ">
                {tags.map((name) => (
                  <span key={name}>#{name}</span>
                ))}
              </span>
            )}
          </span>
        </span>
      </Link>
    </li>
  );
}
