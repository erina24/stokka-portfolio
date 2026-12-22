// ホーム(UI-015)の「期限が近い備蓄」に出す在庫を選ぶ(画面設計 UI-015・モック v1.0 #104)
// - 0個・なくなった在庫、期限なし、もう期限が切れた在庫は出さない(モック v1.0 と同じ)
// - 期限が近い順に、上から HOME_STOCK_COUNT 件だけ(「数件」を 3件にしたのは Claude の案)
import { compareByExpiry, isUsedUp, todayInTokyo } from "./expiry";
import type { Stock } from "./types";

export const HOME_STOCK_COUNT = 3;

// ホームに出せる在庫(0個・期限なし・期限切れをのぞく)を、期限が近い順に全部返す
export function homeCandidates(stocks: readonly Stock[], today: string = todayInTokyo()): Stock[] {
  return stocks
    .filter((stock) => !isUsedUp(stock) && stock.expires_on !== null && stock.expires_on >= today)
    .sort(compareByExpiry);
}

// 上から count 件と、出しきれなかった件数(「ほか〇件」に使う)
export function nearExpiryStocks(
  stocks: readonly Stock[],
  today: string = todayInTokyo(),
  count: number = HOME_STOCK_COUNT,
): { shown: Stock[]; rest: number } {
  const candidates = homeCandidates(stocks, today);
  return { shown: candidates.slice(0, count), rest: Math.max(candidates.length - count, 0) };
}
