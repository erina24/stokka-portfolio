import { apiFetch } from "../apiClient";
import { getSubscription } from "../billing";
import { STOCK_API_MODE, stockApi } from "./api";
import { collectTags } from "./tags";

// 用途タグ(#134)の呼び出し口。お試し(mock)モードは、手元の備蓄からタグを集める。

export type StockTag = { id: string; name: string; stock_count: number };

/** 家庭のタグ(GET /v1/stock-tags)。登録画面で「前に使ったタグ」として出す */
export async function fetchStockTags(): Promise<string[]> {
  if (STOCK_API_MODE === "mock") return collectTags(await stockApi.listStocks());
  const res = await apiFetch<{ items: StockTag[] }>("/v1/stock-tags");
  return res.body.items.map((tag) => tag.name);
}

/**
 * タグを付ける・外す(有料の機能)が使えるか(lib/billing.ts の getSubscription の paid_features_enabled・#124)。
 * 分からないとき(通信のエラーなど)は null。そのときは画面で止めず、保存のときのサーバーの判定にまかせる。
 */
export async function fetchPaidFeaturesEnabled(): Promise<boolean | null> {
  if (STOCK_API_MODE === "mock") return true; // お試しデータは、お試し中と同じに使える
  try {
    return (await getSubscription()).paid_features_enabled;
  } catch {
    return null;
  }
}
