import type { ExpiryPrecision, Stock } from "./types";

// 期限の計算は日本時間の日付で行う(API設計 §1-3)。
// 日付は "YYYY-MM-DD" の文字列のまま比べる(文字列の大小 = 日付の前後)。

/** 日本時間の今日を "YYYY-MM-DD" で返す */
export function todayInTokyo(now: Date = new Date()): string {
  // en-CA は YYYY-MM-DD の形で出る
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tokyo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

function pad(n: number) {
  return String(n).padStart(2, "0");
}

/** その月の最後の日("YYYY-MM-DD")。month は 1〜12 */
export function lastDayOfMonth(year: number, month: number): string {
  const day = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return `${year}-${pad(month)}-${pad(day)}`;
}

/** 暦の上で1か月先の日(1/31 → 2/28 のように月末に合わせる) */
export function addOneMonth(date: string): string {
  const [y, m, d] = date.split("-").map(Number);
  const ny = m === 12 ? y + 1 : y;
  const nm = m === 12 ? 1 : m + 1;
  const last = Number(lastDayOfMonth(ny, nm).slice(8));
  return `${ny}-${pad(nm)}-${pad(Math.min(d, last))}`;
}

export type ExpiryBadge = "expired" | "soon" | null;

/**
 * 期限のバッジ(画面設計 4-3)
 * - 期限切れ(赤): 今日より前。期限当日は期限切れにしない
 * - 1か月以内(オレンジ): 今日〜暦の1か月先まで(当日を含む)
 * - 期限なし(null): バッジなし
 */
export function expiryBadge(expiresOn: string | null, today: string = todayInTokyo()): ExpiryBadge {
  if (expiresOn === null) return null;
  if (expiresOn < today) return "expired";
  if (expiresOn <= addOneMonth(today)) return "soon";
  return null;
}

/** 表示用:日まで → 「2027年7月15日」、年・月だけ → 「2027年7月」、期限なし → 「期限なし」 */
export function formatExpiry(expiresOn: string | null, precision: ExpiryPrecision | null): string {
  if (expiresOn === null) return "期限なし";
  const [y, m, d] = expiresOn.split("-").map(Number);
  return precision === "month" ? `${y}年${m}月` : `${y}年${m}月${d}日`;
}

/** 並べる順: 期限が近い順(同じ期限なら先に登録した順)。期限なしは最後(API と同じ) */
export function compareByExpiry(
  a: Pick<Stock, "id" | "expires_on">,
  b: Pick<Stock, "id" | "expires_on">,
) {
  const x = a.expires_on;
  const y = b.expires_on;
  const byDate = x === y ? 0 : x === null ? 1 : y === null ? -1 : x.localeCompare(y);
  return byDate || Number(a.id) - Number(b.id);
}

/** 数量0(数で管理)・なくなった(大袋)の在庫か */
export function isUsedUp(stock: Pick<Stock, "quantity_type" | "quantity" | "remaining_level">) {
  return stock.quantity_type === "bulk"
    ? stock.remaining_level === "empty"
    : (stock.quantity ?? 0) === 0;
}

/**
 * 期限切れ・期限が近い(1か月以内)の数。在庫一覧の上の「備蓄状況のカード」で使う。
 * 期限なしと、数量0・なくなった在庫は数えない。
 */
export function countExpiryAlerts(
  stocks: readonly Stock[],
  today: string = todayInTokyo(),
): { expired: number; soon: number } {
  const counts = { expired: 0, soon: 0 };
  for (const stock of stocks) {
    if (isUsedUp(stock)) continue;
    const badge = expiryBadge(stock.expires_on, today);
    if (badge) counts[badge] += 1;
  }
  return counts;
}

/** 今日から期限まであと何日か(期限当日は 0、過ぎたらマイナス) */
export function daysUntil(expiresOn: string, today: string = todayInTokyo()): number {
  const toUtc = (d: string) => {
    const [y, m, day] = d.split("-").map(Number);
    return Date.UTC(y, m - 1, day);
  };
  return Math.round((toUtc(expiresOn) - toUtc(today)) / 86_400_000);
}
