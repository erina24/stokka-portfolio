"use client";

// UI-015 ホーム(#145・画面設計 UI-015・モック v1.0 #104)
// - おすすめ:開いただけでは AI を呼ばない(提案の回数を使わない)。今日のごはんの画面への入口にする
// - 期限が近い備蓄:在庫の API から、期限が近い3件(lib/stock/home.ts)。4件目からは「ほか〇件」と出す
// - 在庫の行の見た目は、備蓄一覧(items/page.tsx)と同じ rs-card を使う

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ApiError, STOCK_API_MODE, stockApi } from "@/lib/stock/api";
import { expiryBadge, formatExpiry, todayInTokyo } from "@/lib/stock/expiry";
import { nearExpiryStocks } from "@/lib/stock/home";
import { FALLBACK_OPTIONS, REMAINING_LABELS, labelOf } from "@/lib/stock/options";
import type { Stock, StockOptions } from "@/lib/stock/types";
import { Icon } from "../items/Icon";
import styles from "./home.module.css";

const MEAL_READY = STOCK_API_MODE === "api" || process.env.NODE_ENV === "development";

export function HomeView() {
  const [items, setItems] = useState<Stock[] | null>(null);
  const [options, setOptions] = useState<StockOptions>(FALLBACK_OPTIONS);
  const [error, setError] = useState<ApiError | null>(null);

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
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "UNKNOWN", ""));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const today = todayInTokyo();
  const { shown: near, rest } =
    items === null ? { shown: [], rest: 0 } : nearExpiryStocks(items, today);

  return (
    <>
      <h1 className="rs-h1">今日、何を使う?</h1>
      <p className="rs-lead">備蓄から、家族の一品を。</p>

      <section className={styles.meal} aria-labelledby="home-meal-title">
        <span className={styles.pill}>期限が近い食材から</span>
        <h2 id="home-meal-title">今日のごはんを探す</h2>
        <p className={styles.mealText}>
          {near[0]
            ? `いちばん期限が近いのは「${near[0].name}」です。使えるレシピを探しましょう。`
            : "家にある備蓄から、家族に合うレシピを探します。"}
        </p>
        {MEAL_READY ? (
          <Link href="/suggest" className="rs-btn">
            レシピを探す
            <Icon name="chevronRight" size={16} />
          </Link>
        ) : (
          <button type="button" className="rs-btn" disabled title="準備中">
            レシピを探す
          </button>
        )}
      </section>

      <section className={styles.section} aria-labelledby="home-stock-title">
        <div className={styles.sectionHead}>
          <h2 id="home-stock-title">期限が近い備蓄</h2>
          <Link href="/items" className={styles.more}>
            {rest > 0 && <span className={styles.rest}>ほか{rest}件 ·</span>}
            すべて見る
            <Icon name="chevronRight" size={14} />
          </Link>
        </div>

        {error ? (
          <div className="rs-message" role="alert">
            {error.status === 401 ? (
              <>
                <p>ログインの期限が切れました。もう一度ログインしてください。</p>
                <Link href="/login" className="rs-btn">
                  ログイン画面へ
                </Link>
              </>
            ) : (
              <>
                <p>うまくいきませんでした。もう一度お試しください。</p>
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
        ) : near.length === 0 ? (
          <div className="rs-empty">
            <Icon name="package" size={42} />
            <p>表示できる備蓄品がありません。</p>
          </div>
        ) : (
          <ul className="rs-list" aria-label={`期限が近い備蓄 ${near.length}件`}>
            {near.map((item) => (
              <HomeStockRow key={item.id} item={item} options={options} today={today} />
            ))}
          </ul>
        )}
      </section>

      <div className="rs-action-stack">
        <Link href="/items/new" className="rs-btn rs-btn-sub">
          <Icon name="plus" size={17} />
          備蓄を登録
        </Link>
      </div>
    </>
  );
}

// 期限が近い3件だけなので、バッジは「今日まで」「1か月以内」(期限切れは出さない)
function HomeStockRow({
  item,
  options,
  today,
}: {
  item: Stock;
  options: StockOptions;
  today: string;
}) {
  const badge = expiryBadge(item.expires_on, today);
  const label = badge === "soon" ? (item.expires_on === today ? "今日まで" : "1か月以内") : null;
  const amount =
    item.quantity_type === "bulk"
      ? item.remaining_level
        ? REMAINING_LABELS[item.remaining_level]
        : "―"
      : `残り ${item.quantity ?? 0}${labelOf(options.units, item.unit_code) ?? ""}`;
  return (
    <li className={`rs-card ${label ? "soon" : "standard"}`}>
      <span className="rs-card-main">
        <b>{item.name}</b>
        <small>{amount}</small>
        <small>{formatExpiry(item.expires_on, item.expiry_precision)}</small>
      </span>
      {label && <span className="rs-days">{label}</span>}
    </li>
  );
}
