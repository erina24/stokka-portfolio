"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { Button, CategoryIllustration, LoadingStatus } from "@/components/shared-ui/primitives";
import sharedStyles from "@/components/shared-ui/shared-ui.module.css";
import { Icon } from "@/app/items/Icon";
import { ApiError, apiFetch } from "@/lib/apiClient";
import { auth } from "@/lib/firebase";
import { STOCK_API_MODE, stockApi } from "@/lib/stock/api";
import {
  canRegister,
  groupTemplates,
  initialSelection,
  registerSelected,
  registrationFailure,
  toggleSelection,
  type RegistrationResult,
  type StockTemplate,
} from "@/lib/stock/recommended";
import { readDraft, saveDraft } from "@/components/onboarding/drafts";
import { OnboardingProgress } from "@/components/onboarding/OnboardingProgress";
import { useOnboarding } from "@/components/onboarding/useOnboarding";
import onboardingStyles from "@/components/onboarding/onboarding.module.css";
import styles from "./recommended.module.css";

type Templates =
  | { status: "loading" }
  | { status: "error"; unauthorized: boolean }
  | { status: "ready"; items: StockTemplate[]; selected: Set<string> };

// Stockpile groups are presentation groups, separate from the classification sent to the API.
const groupArt = {
  water: "drinks",
  staple: "staple",
  main_dish: "fish",
  side_dish: "vegetable",
} as const;

function GroupIllustration({ code, items }: { code: string | null; items: StockTemplate[] }) {
  if (code === "ready_to_eat") {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src="/recommended-stock/dry-bread.svg" width={52} height={46} alt="" />;
  }
  const category =
    code && Object.hasOwn(groupArt, code)
      ? groupArt[code as keyof typeof groupArt]
      : items.every((item) => item.category_major_code === "baby")
        ? "baby"
        : "other";
  return <CategoryIllustration category={category} />;
}

async function read<T>(path: string, signal: AbortSignal): Promise<T> {
  await auth.authStateReady();
  signal.throwIfAborted();
  return (await apiFetch<T>(path, { signal })).body;
}

export default function RecommendedStockPage() {
  const router = useRouter();
  const [templates, setTemplates] = useState<Templates>({ status: "loading" });
  const [family, setFamily] = useState<"loading" | "ready" | "error">("loading");
  const [templateAttempt, setTemplateAttempt] = useState(0);
  const [familyAttempt, setFamilyAttempt] = useState(0);
  const idPrefix = useId();
  const [localResults, setResults] = useState(new Map<string, RegistrationResult>());
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [closedGroups, setClosedGroups] = useState<Set<string | null>>(() => new Set());

  function rememberGroupState(code: string | null, open: boolean) {
    if (closedGroups.has(code) === !open) return;
    const next = new Set(closedGroups);
    if (open) next.delete(code);
    else next.add(code);
    saveDraft(identity, 2, next);
    setClosedGroups(next);
  }
  const apiMode = STOCK_API_MODE === "api";
  const guide = useOnboarding(2, apiMode);
  const progress = guide.progress;
  const identity = guide.identity;
  useEffect(() => {
    const draft = identity && readDraft<Set<string | null>>(identity, 2);
    if (draft) setClosedGroups(draft);
  }, [identity]);
  const results = new Map<string, RegistrationResult>([
    ...Object.entries(guide.journal),
    ...localResults,
  ]);
  const selected = progress?.selected
    ? new Set(progress.selected)
    : templates.status === "ready"
      ? templates.selected
      : new Set<string>();
  const canSave =
    apiMode &&
    !guide.checking &&
    !guide.unverified &&
    templates.status === "ready" &&
    [...selected].some((id) => canRegister(results.get(id)));
  const savedCount = [...results.values()].filter((result) => result === "saved").length;
  const hasUnknown = [...results.values()].includes("unknown");
  const unauthorized = [...results.values()].includes("unauthorized");

  useEffect(() => {
    const request = new AbortController();
    const { signal } = request;
    read<{ items: StockTemplate[] }>("/v1/stock-templates", signal)
      .then(({ items }) => {
        if (!signal.aborted)
          setTemplates({ status: "ready", items, selected: initialSelection(items) });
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
  }, [templateAttempt]);

  useEffect(() => {
    const request = new AbortController();
    const { signal } = request;
    read("/v1/family", signal)
      .then(() => {
        if (!signal.aborted) setFamily("ready");
      })
      .catch(() => {
        if (!signal.aborted) setFamily("error");
      });
    return () => request.abort();
  }, [familyAttempt]);

  function retryTemplates() {
    setTemplates({ status: "loading" });
    setTemplateAttempt((attempt) => attempt + 1);
  }

  function retryFamily() {
    setFamily("loading");
    setFamilyAttempt((attempt) => attempt + 1);
  }

  async function saveSelection() {
    if (!canSave || templates.status !== "ready" || savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    let navigating = false;
    try {
      const next = await registerSelected(
        templates.items,
        selected,
        results,
        (payload) =>
          guide.registerTemplate(payload.template_id, () => stockApi.createStock(payload)),
        (error) => registrationFailure(error instanceof ApiError ? error.status : undefined),
      );
      setResults(next);
      if (
        ![...next.values()].includes("unknown") &&
        [...selected].every((id) => next.get(id) === "saved")
      ) {
        if (progress) navigating = guide.next();
        else {
          router.push("/items?saved=1");
          navigating = true;
        }
      }
    } finally {
      if (!navigating) {
        savingRef.current = false;
        setSaving(false);
      }
    }
  }

  return (
    <div className={styles.page}>
      {progress && (
        <OnboardingProgress
          step={2}
          identity={identity}
          onLeave={() => saveDraft(identity, 2, closedGroups)}
          progress={progress}
          onClose={saving ? undefined : guide.dismiss}
        />
      )}
      {guide.unverified && (
        <p role="alert">登録履歴を確認できませんでした。再読み込みしてから操作してください。</p>
      )}
      {saving ? (
        <span className={styles.back} aria-disabled="true">
          <Icon name="back" size={16} /> 戻る
        </span>
      ) : (
        <Link className={styles.back} href={progress ? "/family?onboarding=1" : "/family"}>
          <Icon name="back" size={16} /> 戻る
        </Link>
      )}
      <h1 className={progress ? onboardingStyles.heading : undefined}>
        {progress ? (
          <>
            <span>これから備えたい</span>
            <wbr />
            <span>ものを選ぼう</span>
          </>
        ) : (
          "おすすめの備蓄"
        )}
      </h1>
      <p className={styles.lead}>
        備えたい物を選んでください。チェックした食品は数量0でストック一覧に登録します。
        実際の数量や期限はあとで入力できます。
      </p>

      {templates.status === "loading" && (
        <p className="rs-loading" role="status">
          ひな形を読み込み中…
        </p>
      )}
      {templates.status === "error" && (
        <div className="rs-message">
          <p role="alert">
            {templates.unauthorized
              ? "ひな形を見るにはログインしてください。"
              : "ひな形を取得できませんでした。"}
          </p>
          {templates.unauthorized && (
            <Link className="rs-btn" href="/login">
              ログインへ
            </Link>
          )}
          <button className="rs-btn rs-btn-sub" type="button" onClick={retryTemplates}>
            再読み込み
          </button>
        </div>
      )}
      {templates.status === "ready" &&
        (templates.items.length === 0 ? (
          <div className="rs-empty" role="status">
            <p>表示できるひな形はありません。</p>
          </div>
        ) : (
          <>
            {family === "loading" && (
              <p className="rs-loading" role="status">
                家族情報を確認中…
              </p>
            )}
            {family === "error" && (
              <div className="rs-message">
                <p role="alert">家族情報を取得できませんでした。品物は選べます。</p>
                <button className="rs-btn rs-btn-sub" type="button" onClick={retryFamily}>
                  家族情報を再読み込み
                </button>
              </div>
            )}
            <div className={styles.groups}>
              {groupTemplates(templates.items).map(({ code, name, items }) => (
                <details
                  className={styles.group}
                  key={code === null ? "ungrouped" : `group:${code}`}
                  open={!closedGroups.has(code)}
                  onToggle={(event) => rememberGroupState(code, event.currentTarget.open)}
                >
                  <summary>
                    <span className={styles.art}>
                      <GroupIllustration code={code} items={items} />
                    </span>
                    {name}
                  </summary>
                  <ul className={styles.items}>
                    {items.map((item) => {
                      const id = `${idPrefix}-${item.template_id}`;
                      return (
                        <li className={styles.item} key={item.template_id}>
                          <label htmlFor={id}>
                            <input
                              id={id}
                              type="checkbox"
                              checked={selected.has(item.template_id)}
                              disabled={saving || !canRegister(results.get(item.template_id))}
                              onChange={() => {
                                if (savingRef.current) return;
                                const next = toggleSelection(selected, item.template_id);
                                if (progress && !guide.selectTemplates(next)) return;
                                setTemplates((current) =>
                                  current.status === "ready"
                                    ? { ...current, selected: next }
                                    : current,
                                );
                              }}
                            />
                            <span>
                              {item.name}
                              {results.get(item.template_id) === "saved" && "（登録済み）"}
                              {results.get(item.template_id) === "unknown" && "（結果不明）"}
                            </span>
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                </details>
              ))}
            </div>
          </>
        ))}

      <div className={styles.actions}>
        <Button disabled={saving || !canSave} onClick={saveSelection}>
          {progress ? "選んだ食品を登録して次へ" : "選んだ食品を登録する"}
        </Button>
        <LoadingStatus message={saving ? "選んだ備蓄を登録しています…" : undefined} />
        <div className={styles.pending} role="status">
          {savedCount > 0 && <p>{savedCount}品を登録しました。</p>}
          {!apiMode && <p>登録するにはストック一覧をAPIモードで開いてください。</p>}
          {unauthorized && (
            <p>
              ログインの状態を確認してください。再ログインする前にストック一覧で登録済みの品物を確認してください。
            </p>
          )}
          {templates.status === "ready" && [...results.values()].includes("invalid") && (
            <>
              <p>ひな形の内容が登録条件に合わない品物があります。</p>
              <ul>
                {templates.items
                  .filter((item) => results.get(item.template_id) === "invalid")
                  .map((item) => (
                    <li key={item.template_id}>{item.name}</li>
                  ))}
              </ul>
            </>
          )}
          {hasUnknown && (
            <p>登録結果が不明な品物があります。再送せず、ストック一覧で確認してください。</p>
          )}
        </div>
        {progress ? (
          <Button variant="secondary" disabled={saving} onClick={guide.next}>
            今回は選ばず次へ進む
          </Button>
        ) : saving ? (
          <Button variant="secondary" disabled>
            あとで
          </Button>
        ) : (
          <Link
            className={`${sharedStyles.button} ${sharedStyles.secondary} ${styles.later}`}
            href="/items"
          >
            あとで
          </Link>
        )}
      </div>
    </div>
  );
}
