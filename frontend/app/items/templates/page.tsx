"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ApiError } from "@/lib/apiClient";
import type { StockTemplate } from "@/lib/stock/recommended";
import { templateHref, templateSubLabel } from "@/lib/stock/templates";
import { fetchStockTemplates } from "@/lib/stock/templates-api";
import { OnboardingProgress } from "@/components/onboarding/OnboardingProgress";
import { useOnboarding } from "@/components/onboarding/useOnboarding";
import { foodDraftHref, forgetFoodRoute } from "@/components/onboarding/drafts";
import { STOCK_API_MODE } from "@/lib/stock/api";
import { Icon } from "../Icon";
import styles from "./templates.module.css";

type Templates =
  | { status: "loading" }
  | { status: "error"; unauthorized: boolean }
  | { status: "ready"; items: StockTemplate[] };

// UI-006 の「食品から選ぶ」(食品のひな形 #133)。モック v1.0 の templates 画面に合わせる。
export default function StockTemplatesPage() {
  const guide = useOnboarding(3, STOCK_API_MODE === "api");
  const [templates, setTemplates] = useState<Templates>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    const { signal } = request;
    fetchStockTemplates(signal)
      .then((items) => {
        if (!signal.aborted) setTemplates({ status: "ready", items });
      })
      .catch((error: unknown) => {
        if (!signal.aborted) {
          setTemplates({
            status: "error",
            unauthorized: error instanceof ApiError && error.status === 401,
          });
        }
      });
    return () => request.abort();
  }, [attempt]);

  function retry() {
    setTemplates({ status: "loading" });
    setAttempt((n) => n + 1);
  }

  return (
    <>
      {guide.progress && (
        <OnboardingProgress
          step={3}
          progress={guide.progress}
          identity={guide.identity}
          onClose={guide.dismiss}
        />
      )}
      <Link
        href={guide.progress ? foodDraftHref(guide.identity) : "/items/new"}
        className="rs-back"
      >
        <Icon name="back" size={16} />
        戻る
      </Link>
      <h1 className="rs-h1">食品から選ぶ</h1>
      <p className="rs-lead">近い食品を選び、数量と期限を入力します。</p>

      {templates.status === "loading" && (
        <p className="rs-loading" role="status">
          食品を読みこんでいます…
        </p>
      )}

      {templates.status === "error" &&
        (templates.unauthorized ? (
          <div className="rs-load-error" role="alert">
            <p>ログインの期限が切れました。もう一度ログインしてください。</p>
            <Link href="/login" className="rs-btn">
              ログイン画面へ
            </Link>
          </div>
        ) : (
          <div className="rs-load-error" role="alert">
            <p>食品の一覧を読みこめませんでした。</p>
            <button type="button" className="rs-btn" onClick={retry}>
              もう一度読みこむ
            </button>
          </div>
        ))}

      {templates.status === "ready" &&
        (templates.items.length === 0 ? (
          <p className="rs-empty">選べる食品がまだありません。</p>
        ) : (
          <ul className={styles.templates}>
            {templates.items.map((item) => (
              <li key={item.template_id}>
                <Link
                  href={templateHref(item.template_id)}
                  className={styles.template}
                  onNavigate={() => forgetFoodRoute(guide.identity, templateHref(item.template_id))}
                >
                  <Icon name="package" size={20} />
                  <span>
                    <b>{item.name}</b>
                    <small>{templateSubLabel(item)}</small>
                  </span>
                  <Icon name="chevronRight" size={18} />
                </Link>
              </li>
            ))}
          </ul>
        ))}
    </>
  );
}
