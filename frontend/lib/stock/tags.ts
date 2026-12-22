import type { Stock, StockCreate } from "./types";

// 用途タグ(#134・API設計 §3-6)。画面では「#キャンプ」のように # を付けて見せ、API には # なしで送る。
// 数の上限・入力の直し方は backend/schemas/stock.py と同じにしています(サーバーでも確かめる)。

export const TAG_NAME_MAX_LENGTH = 20;
export const TAGS_PER_STOCK = 5;

// 有料なのは、タグを付ける・外すことだけ。付いているタグを見る・しぼりこむのは無料でもできる
// (お試しが終わっても、付けたタグは使える。12/5 Discord でひとみさん・ゆりさんと決定)

export type TagResult = { ok: true; name: string } | { ok: false; message: string };

/** 入力されたタグを API と同じ形に直す(前後の空白を取り、先頭の # / ＃ を1つ外す) */
export function normalizeTag(raw: string): TagResult {
  let name = raw.trim();
  if (name.startsWith("#") || name.startsWith("＃")) name = name.slice(1).trim();
  if (!name) return { ok: false, message: "タグの名前を入れてください。" };
  if (name.startsWith("#") || name.startsWith("＃")) {
    return { ok: false, message: "# は1つだけにしてください。" };
  }
  if ([...name].length > TAG_NAME_MAX_LENGTH) {
    return { ok: false, message: `タグは${TAG_NAME_MAX_LENGTH}文字までです。` };
  }
  // 改行などの見えない文字(制御文字)は使えない
  if (/\p{Cc}/u.test(name)) return { ok: false, message: "使えない文字が入っています。" };
  return { ok: true, name };
}

/** 選んだタグに1つ足す。同じ名前はそのまま(2つにしない) */
export function addTag(tags: string[], raw: string): { tags: string[]; error?: string } {
  const result = normalizeTag(raw);
  if (!result.ok) return { tags, error: result.message };
  if (tags.includes(result.name)) return { tags };
  if (tags.length >= TAGS_PER_STOCK) {
    return { tags, error: `タグは1つの備蓄に${TAGS_PER_STOCK}つまでです。` };
  }
  return { tags: [...tags, result.name] };
}

/** 保存する中身にタグを入れる。タグがないときは送らない(無料の家庭でも、ふだんどおり登録できる) */
export function withTags(payload: StockCreate, tags: string[]): StockCreate {
  return tags.length > 0 ? { ...payload, tags } : payload;
}

/** 在庫のタグ(古いお試しデータには tags がないので [] にする) */
export function tagsOf(stock: Stock): string[] {
  return stock.tags ?? [];
}

/** 一覧に出ている備蓄のタグ(はじめに出てきた順・同じ名前は1つ) */
export function collectTags(items: Stock[]): string[] {
  return [...new Set(items.flatMap(tagsOf))];
}

/** タグでしぼる。null のときは しぼらない */
export function filterByTag(items: Stock[], tag: string | null): Stock[] {
  return tag === null ? items : items.filter((item) => tagsOf(item).includes(tag));
}
