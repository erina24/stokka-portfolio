"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, cookApi } from "@/lib/cook/api";
import {
  buildCompleteRequest,
  buildCookPreview,
  canConfirm,
  newIdempotencyKey,
  nextLowerLevel,
  rowsToUpdate,
} from "@/lib/cook/preview";
import type { CookPreviewRow, CookStockUse } from "@/lib/cook/types";
import { stockApi } from "@/lib/stock/api";
import { formatExpiry } from "@/lib/stock/expiry";
import { FALLBACK_OPTIONS, REMAINING_LABELS, labelOf } from "@/lib/stock/options";
import type { RemainingLevel } from "@/lib/stock/types";
import styles from "./CookConfirmDialog.module.css";

// UI-010 レシピ詳細の「作った」→ 確認のポップアップ(画面設計 UI-010・API設計 §7-6)
// 見た目は D案モック v1.0(#104)、言葉は 12/13 の言葉の統一案(「在庫」→「ストック」)にそろえている。
// - 開いたら、いまのストックを読みこんで「次のストックを減らします」と、減る前→減ったあと・たりない数を出す
// - 大袋は、使ったあとの残量を選ぶ(たっぷり/半分/少し/なくなった)
// - 「減らす」で API を呼ぶ。「やめる」は何も更新しない
// - 減らしたらストック一覧へ行き、「ストックを減らしました」を出す(/items?cooked=1)
//
// 使い方(レシピ詳細の画面から):
//   <CookConfirmDialog open={open} recipeId="901" recipeName="料理A"
//     suggestionId="601" stockUses={detail.stock_uses} onClose={() => setOpen(false)} />

type Props = {
  open: boolean;
  recipeId: string;
  recipeName: string;
  suggestionId: string;
  stockUses: CookStockUse[];
  onClose: () => void;
};

type Phase = "loading" | "loadError" | "ready" | "saving" | "recorded";

const LEVELS: RemainingLevel[] = ["full", "half", "low", "empty"];

export function CookConfirmDialog(props: Props) {
  if (!props.open) return null;
  // 開くたびに中身(冪等キーなど)を作り直す
  return <DialogBody {...props} />;
}

function DialogBody({ recipeId, recipeName, suggestionId, stockUses, onClose }: Props) {
  const router = useRouter();
  const [phase, setPhase] = useState<Phase>("loading");
  const [rows, setRows] = useState<CookPreviewRow[]>([]);
  const [levels, setLevels] = useState<Record<string, RemainingLevel | undefined>>({});
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  // 今回1回の「作った」のキー。通信に失敗して押し直しても同じキーなので、二重に減らない
  const [idempotencyKey] = useState(newIdempotencyKey);
  const titleRef = useRef<HTMLHeadingElement>(null);
  // 送っている途中かどうか。state(phase)は画面の書きかえまで変わらないので、
  // 同じ瞬間に2回押されたとき(自動操作など)は、こちらで2回目を止める(IT-09)
  const sendingRef = useRef(false);

  const load = useCallback(async () => {
    setPhase("loading");
    try {
      const stocks = await stockApi.listStocks();
      const next = buildCookPreview(stockUses, stocks);
      setRows(next);
      setLevels(
        Object.fromEntries(
          next
            .filter((r) => r.kind === "bulk" && r.stock)
            .map((r) => [r.stock!.id, nextLowerLevel(r.stock!.remaining_level)]),
        ),
      );
      setPhase("ready");
    } catch {
      setPhase("loadError");
    }
  }, [stockUses]);

  useEffect(() => {
    void load();
  }, [load]);

  // 開いたら見出しにフォーカス、閉じたら「作った」ボタンに戻す
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    titleRef.current?.focus();
    return () => opener?.focus?.();
  }, []);

  const saving = phase === "saving";

  // Esc で「やめる」(減らしている途中は閉じない)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !saving) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [saving, onClose]);

  async function confirm() {
    if (sendingRef.current) return; // 2回目は送らない
    sendingRef.current = true;
    setSaveError(null);
    setPhase("saving");
    try {
      const request = buildCompleteRequest(suggestionId, idempotencyKey, rows, levels);
      await cookApi.completeCooking(recipeId, request, stockUses);
      // 減らすストックがないときも「作った」は記録する(#138 で調理済みになる)。そのときはストック一覧へ行かず、ここで伝える
      if (request.expected_stock_versions.length === 0) setPhase("recorded");
      else router.push("/items?cooked=1"); // ストック一覧で「ストックを減らしました」を出す
      // うまくいったら、画面を離れるまで sendingRef は true のまま(もう送らない)
    } catch (e) {
      setSaveError(e instanceof ApiError ? e : new ApiError(0, "NETWORK", ""));
      setPhase("ready");
      sendingRef.current = false; // 失敗したときだけ、押し直せるようにもどす(同じキーなので二重には減らない)
    }
  }

  const blocked = rows.some((r) => r.status === "changed");
  const willReduce = rowsToUpdate(rows).length > 0; // 減らすストックがないときは「作った」の記録だけ
  const short = rows.some((r) => (r.shortage ?? 0) > 0);

  return (
    <div className={styles.back}>
      <div
        className={styles.dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="cook-title"
        aria-describedby="cook-lead"
      >
        <h2 id="cook-title" className={styles.title} ref={titleRef} tabIndex={-1}>
          使ったストックを確認
        </h2>

        {phase === "loading" ? (
          <p id="cook-lead" className={styles.muted} aria-live="polite">
            ストックを確かめています…
          </p>
        ) : phase === "recorded" ? (
          <p id="cook-lead" className={styles.lead} role="status">
            作ったことを記録しました。減らすストックはありませんでした。
          </p>
        ) : phase === "loadError" ? (
          <div id="cook-lead" className={styles.error} role="alert">
            <p>ストックを読みこめませんでした。もう一度お試しください。</p>
            <button type="button" className={styles.cancel} onClick={() => void load()}>
              再読み込み
            </button>
          </div>
        ) : (
          <>
            <p id="cook-lead" className={styles.lead}>
              「{recipeName}」で使ったストックを、期限が近い物から減らします。
            </p>
            {rows.length === 0 ? (
              <p className={styles.muted}>このレシピで減らすストックはありません。</p>
            ) : (
              <ul className={styles.list}>
                {rows.map((row, i) => (
                  <PreviewItem
                    key={row.use.stock_id ?? `gone-${i}`}
                    row={row}
                    level={row.stock ? levels[row.stock.id] : undefined}
                    disabled={saving}
                    onLevel={(lv) =>
                      row.stock && setLevels((prev) => ({ ...prev, [row.stock!.id]: lv }))
                    }
                  />
                ))}
              </ul>
            )}
            {short && (
              <p className={styles.warning}>家にある数が足りないものは、0まで減らします。</p>
            )}
            {blocked && (
              <p className={styles.error} role="alert">
                提案のあとでストックが変わったため、このままでは減らせません。もう一度提案を出してください。
              </p>
            )}
            {saveError && <SaveError error={saveError} />}
          </>
        )}

        {phase === "recorded" ? (
          <div className={styles.actions}>
            <button type="button" className={styles.confirm} onClick={() => router.push("/items")}>
              ストック一覧へ
            </button>
          </div>
        ) : (
          <div className={styles.actions}>
            <button type="button" className={styles.cancel} onClick={onClose} disabled={saving}>
              やめる
            </button>
            <button
              type="button"
              className={styles.confirm}
              onClick={() => void confirm()}
              disabled={phase !== "ready" || !canConfirm(rows, levels)}
              aria-busy={saving}
            >
              {willReduce
                ? saving
                  ? "減らしています…"
                  : "減らす"
                : saving
                  ? "記録しています…"
                  : "作った"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function unitLabel(code: string | null) {
  return labelOf(FALLBACK_OPTIONS.units, code) ?? "";
}

function PreviewItem({
  row,
  level,
  disabled,
  onLevel,
}: {
  row: CookPreviewRow;
  level: RemainingLevel | undefined;
  disabled: boolean;
  onLevel: (lv: RemainingLevel) => void;
}) {
  const { use, stock } = row;
  const unit = unitLabel(use.unit_code ?? stock?.unit_code ?? null);
  const used = row.before !== null && row.after !== null ? row.before - row.after : null;
  return (
    <li className={styles.item}>
      <div className={styles.ingredient}>
        <span>
          {use.stock_name} <small>{formatExpiry(use.expires_on, use.expiry_precision)}</small>
        </span>
        {row.status === "ok" && row.kind === "count" && (
          <small>
            残り {row.before}
            {unit} → {row.after}
            {unit}
          </small>
        )}
      </div>

      {row.status === "missing" && (
        <p className={styles.warn}>このストックが見つからないため、減らしません。</p>
      )}
      {row.status === "changed" && (
        <p className={styles.warn}>提案のあとで、このストックが変わりました。</p>
      )}
      {row.status === "unknown" && (
        <p className={styles.warn}>使う量がわからないため、減らしません。</p>
      )}

      {/* モック v1.0:「使う量 1缶／減らす量 1缶／不足 0缶」 */}
      {row.status === "ok" && row.kind === "count" && (
        <p className={(row.shortage ?? 0) > 0 ? `${styles.use} ${styles.short}` : styles.use}>
          使う量 {use.quantity}
          {unit}／減らす量 {used}
          {unit}／不足 {row.shortage}
          {unit}
        </p>
      )}

      {/* モック v1.0:「〇〇：使ったあとの残量」を選ぶ */}
      {row.status === "ok" && row.kind === "bulk" && (
        <label className={styles.levels}>
          使ったあとの残量(いま{" "}
          {stock?.remaining_level ? REMAINING_LABELS[stock.remaining_level] : "―"})
          <select
            value={level ?? ""}
            disabled={disabled}
            onChange={(e) => onLevel(e.target.value as RemainingLevel)}
          >
            {LEVELS.map((lv) => (
              <option key={lv} value={lv}>
                {REMAINING_LABELS[lv]}
              </option>
            ))}
          </select>
        </label>
      )}
    </li>
  );
}

function SaveError({ error }: { error: ApiError }) {
  let text = "うまくいきませんでした。もう一度「減らす」を押してください(二重には減りません)。";
  if (error.status === 0)
    text = "通信できませんでした。もう一度「減らす」を押してください(二重には減りません)。";
  if (error.code === "STOCK_CONFLICT")
    text = "提案のあとでストックが変わりました。もう一度提案を出してください。";
  if (error.code === "SUGGESTION_ALREADY_COOKED")
    text =
      "この食事は、もう「作った」を記録しています。もう一度作るときは、新しく提案してください。";
  if (error.code === "SUGGESTION_EXPIRED")
    text = "この提案は期限が切れました。もう一度提案を出してください。";
  if (error.status === 503)
    text = "いまログインの確認ができません。少し待ってから、もう一度お試しください。";
  return (
    <div className={styles.error} role="alert">
      {error.status === 401 ? (
        <p>
          ログインの期限が切れました。<Link href="/login">ログイン画面へ</Link>
        </p>
      ) : (
        <p>{text}</p>
      )}
    </div>
  );
}
