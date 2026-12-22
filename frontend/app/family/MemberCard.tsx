"use client";

// 家族1人ぶんのカード(UI-004):呼び名・区分・苦手な食材・苦手な味付け
// - 苦手な食材は、グループを開いて候補から選ぶ+グループの中・外で自由入力(モック v1.0)
// - 苦手な物は、必要な人だけ入れる

import { useState } from "react";
import {
  AGE_GROUPS,
  MAX_DISLIKE_NAME,
  MAX_NICKNAME,
  addFreeDislike,
  hasDislike,
  toggleDislike,
  visibleFoodTags,
  type AgeGroup,
  type FoodTags,
  type Member,
} from "@/lib/family";
import { Button, IconButton, TextField } from "@/components/shared-ui/primitives";
import ui from "@/components/shared-ui/shared-ui.module.css";
import styles from "./family.module.css";

type Props = {
  index: number;
  member: Member;
  tags: FoodTags;
  error?: string;
  canRemove: boolean;
  onChange: (member: Member) => void;
  onRemove: () => void;
  draftText?: Record<string, string>;
  onDraftText?: (key: string, text: string) => void;
};

export function MemberCard({
  index,
  member,
  tags: allTags,
  error,
  canRemove,
  onChange,
  onRemove,
  draftText,
  onDraftText,
}: Props) {
  // 新しく選ぶ候補からは「すっぱめ」などを外し、もう選んでいる人には残す
  const tags = visibleFoodTags(allTags, member);
  const label = member.nickname?.trim() || `家族${index + 1}`;
  const id = `member-${index}`;

  // 候補のチェックボックス(食材・味付けで共通)
  const check = (kind: "ingredient" | "flavor", code: string, name: string) => (
    <label key={code} className="rs-check">
      <input
        type="checkbox"
        checked={hasDislike(member, { kind, name, tag_code: code, group_code: null })}
        onChange={() =>
          onChange(toggleDislike(member, { kind, name, tag_code: code, group_code: null }))
        }
      />
      {name}
    </label>
  );

  // 自由入力で足した物(候補にない物)は、名前のボタンを押すと消せる
  const freeItems = (groupCode: string | null) =>
    member.dislikes
      .filter((d) => d.tag_code === null && d.group_code === groupCode)
      .map((d) => (
        <button
          key={d.name}
          type="button"
          className="rs-chip"
          aria-label={`${d.name}を外す`}
          onClick={() => onChange(toggleDislike(member, d))}
        >
          {d.name} ×
        </button>
      ));

  return (
    <section className={`${ui.card} ${styles.card}`} aria-labelledby={`${id}-title`}>
      <div className={styles.cardHead}>
        {/* 区分に合わせた家族のイラスト(最新モックの原本 SVG・#229 えなさん) */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          className={styles.avatar}
          src={`/shared-ui/family/${member.age_group}.svg`}
          width={40}
          height={48}
          alt=""
        />
        <strong id={`${id}-title`} className={styles.name}>
          {label}
        </strong>
        {canRemove && (
          <IconButton className={styles.trash} label={`${label}を削除`} onClick={onRemove}>
            <TrashIcon />
          </IconButton>
        )}
      </div>

      <TextField
        id={`${id}-nickname`}
        label="呼び名（任意）"
        description="この画面で見分けるためだけに使います(ごはんの提案には出ません)。"
        error={error}
        value={member.nickname ?? ""}
        maxLength={MAX_NICKNAME}
        onChange={(e) => onChange({ ...member, nickname: e.target.value })}
      />

      <div className="rs-field">
        <label htmlFor={`${id}-age`}>区分</label>
        <select
          id={`${id}-age`}
          className={ui.input}
          value={member.age_group}
          onChange={(e) => onChange({ ...member, age_group: e.target.value as AgeGroup })}
        >
          {AGE_GROUPS.map((g) => (
            <option key={g.value} value={g.value}>
              {g.label}
            </option>
          ))}
        </select>
      </div>

      <fieldset className="rs-field">
        <legend>苦手な食材（必要な人だけ）</legend>
        {tags.ingredient_groups.map((group) => (
          <details key={group.group_code} className={styles.group}>
            <summary>{group.name}</summary>
            <div className={styles.checks}>
              {group.tags.map((t) => check("ingredient", t.code, t.name))}
            </div>
            <FreeInput
              label={`${group.name}で自由入力`}
              draftText={draftText?.[group.group_code]}
              onDraftText={onDraftText && ((text) => onDraftText(group.group_code, text))}
              onAdd={(name) => addFreeDislike(member, name, group.group_code)}
              onChange={onChange}
            />
            <div className="rs-chips">{freeItems(group.group_code)}</div>
          </details>
        ))}
        {tags.ungrouped_ingredients.length > 0 && (
          <div className={styles.checks}>
            {tags.ungrouped_ingredients.map((t) => check("ingredient", t.code, t.name))}
          </div>
        )}
        <FreeInput
          label="ほかの食材を自由入力"
          draftText={draftText?.[""]}
          onDraftText={onDraftText && ((text) => onDraftText("", text))}
          onAdd={(name) => addFreeDislike(member, name, null)}
          onChange={onChange}
        />
        <div className="rs-chips">{freeItems(null)}</div>
      </fieldset>

      <fieldset className="rs-field">
        <legend>苦手な味付け</legend>
        <div className={styles.checks}>
          {tags.flavors.map((t) => check("flavor", t.code, t.name))}
        </div>
      </fieldset>
    </section>
  );
}

// 自由入力の欄と「追加」ボタン
function FreeInput({
  label,
  draftText,
  onDraftText,
  onAdd,
  onChange,
}: {
  label: string;
  draftText?: string;
  onDraftText?: (text: string) => void;
  onAdd: (name: string) => Member | null;
  onChange: (member: Member) => void;
}) {
  const [localText, setLocalText] = useState("");
  const text = onDraftText ? (draftText ?? "") : localText;
  const setText = onDraftText ?? setLocalText;
  const [problem, setProblem] = useState(false);
  const add = () => {
    const next = onAdd(text);
    setProblem(next === null);
    if (next) {
      onChange(next);
      setText("");
    }
  };
  return (
    <div className={styles.freeRow}>
      <input
        className={ui.input}
        aria-label={label}
        placeholder={label}
        value={text}
        maxLength={MAX_DISLIKE_NAME}
        onChange={(e) => setText(e.target.value)}
      />
      <Button variant="secondary" className={styles.addButton} onClick={add}>
        追加
      </Button>
      {problem && <p className="rs-error">入力が空か、もう入っています</p>}
    </div>
  );
}

// ゴミ箱のアイコン(最新モックの削除ボタン)。Icon にないので、ここだけで使う
function TrashIcon() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M3 6h18" />
      <path d="M8 6V4h8v2" />
      <path d="M19 6l-1 14H6L5 6" />
      <path d="M10 11v6M14 11v6" />
    </svg>
  );
}
