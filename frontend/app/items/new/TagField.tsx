"use client";

import { useEffect, useState } from "react";
import { TAGS_PER_STOCK, addTag } from "@/lib/stock/tags";
import { fetchPaidFeaturesEnabled, fetchStockTags } from "@/lib/stock/tags-api";
import styles from "../tags.module.css";
import { Icon } from "../Icon";
import registrationStyles from "./photo/registration.module.css";

// 用途タグの入力欄(#134)。登録画面のフォームの中で使う(修正画面ができたら同じものを使う)。
// - 入れたタグは「#キャンプ ×」で出し、× で外す
// - 前に使ったタグは、押すだけで付けられる
// - タグを付ける・外すのは有料の機能(お試し中は使える)。使えないときは案内だけ出す
// - フォームの fieldset が止まっている間(保存中など)は、ボタンも一緒に止まる
export function TagField({
  value,
  onChange,
  draftText,
  onDraftText,
}: {
  value: string[];
  onChange: (tags: string[]) => void;
  draftText?: string;
  onDraftText?: (text: string) => void;
}) {
  const [localText, setLocalText] = useState("");
  const text = onDraftText ? (draftText ?? "") : localText;
  const setText = onDraftText ?? setLocalText;
  const [error, setError] = useState<string | null>(null);
  const [known, setKnown] = useState<string[]>([]);
  const [paid, setPaid] = useState<boolean | null>(null);

  useEffect(() => {
    let active = true;
    void fetchPaidFeaturesEnabled().then((enabled) => {
      if (active) setPaid(enabled);
    });
    // 前に使ったタグが取れなくても、入力はできる
    fetchStockTags()
      .then((names) => {
        if (active) setKnown(names);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const label = (
    <>
      <span className={registrationStyles.fieldGlyph}>
        <Icon name="tag" size={16} />
      </span>
      用途タグ
    </>
  );
  if (paid === false) {
    return (
      <div className="rs-field">
        <span className={styles.label}>{label}</span>
        <p className="rs-hint">
          タグ付けは、お試し期間中か、有料プランで使えます。既に付けたタグは、備蓄一覧で確認、しぼりこみができます。
        </p>
      </div>
    );
  }

  function add(raw: string) {
    const result = addTag(value, raw);
    setError(result.error ?? null);
    if (!result.error) {
      onChange(result.tags);
      setText("");
    }
  }

  const full = value.length >= TAGS_PER_STOCK;
  const suggestions = known.filter((name) => !value.includes(name));

  return (
    <div className="rs-field">
      <label htmlFor="tag-input">{label}</label>
      <p id="tag-help" className="rs-hint">
        体調不良のとき・キャンプ用など、目じるしを{TAGS_PER_STOCK}つまで付けられます。
      </p>
      {value.length > 0 && (
        <ul className={styles.selected} aria-label="付けるタグ">
          {value.map((name) => (
            <li key={name}>
              <span className={styles.tag}>#{name}</span>
              <button
                type="button"
                className={styles.remove}
                aria-label={`#${name} を外す`}
                onClick={() => {
                  setError(null);
                  onChange(value.filter((tag) => tag !== name));
                }}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className={styles.inputRow}>
        <input
          id="tag-input"
          value={text}
          placeholder="例:キャンプ"
          maxLength={30}
          disabled={full}
          aria-describedby="tag-help"
          aria-invalid={error ? true : undefined}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // Enter で保存しないで、タグを足す(日本語の変換中の Enter は何もしない)
            if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
            e.preventDefault();
            add(text);
          }}
        />
        <button
          type="button"
          className="rs-btn rs-btn-sub"
          disabled={full || !text.trim()}
          onClick={() => add(text)}
        >
          追加
        </button>
      </div>
      {error && (
        <p className="rs-error" role="alert">
          {error}
        </p>
      )}
      {suggestions.length > 0 && !full && (
        <div className="rs-chips" role="group" aria-labelledby="tag-used">
          <span id="tag-used" className="rs-hint">
            前に使ったタグ:
          </span>
          {suggestions.map((name) => (
            <button key={name} type="button" className="rs-chip" onClick={() => add(name)}>
              #{name}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
