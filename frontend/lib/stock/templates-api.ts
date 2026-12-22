import { apiFetch } from "../apiClient";
import { auth } from "../firebase";
import { STOCK_API_MODE } from "./api";
import type { StockTemplate } from "./recommended";
import { MOCK_TEMPLATES } from "./templates";

// GET /v1/stock-templates(#72)。お試し(mock)モードは手元の4つを返す。
export async function fetchStockTemplates(signal?: AbortSignal): Promise<StockTemplate[]> {
  if (STOCK_API_MODE === "mock") return MOCK_TEMPLATES;
  await auth.authStateReady();
  signal?.throwIfAborted();
  return (await apiFetch<{ items: StockTemplate[] }>("/v1/stock-templates", { signal })).body.items;
}
