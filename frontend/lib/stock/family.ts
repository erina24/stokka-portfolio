import { apiFetch } from "../apiClient";
import { STOCK_API_MODE } from "./api";

// 備蓄一覧の「備蓄状況」で使う家族の人数(GET /v1/family の members の数、API設計 §5-1)。
// - お試しデータ(mock)のときは、家族の情報がないので null
// - 取れなかったとき(家族がまだ・通信の失敗)も null にして、一覧はそのまま見られるようにする
export async function getFamilySize(): Promise<number | null> {
  if (STOCK_API_MODE !== "api") return null;
  try {
    const res = await apiFetch<{ members: unknown[] }>("/v1/family");
    return res.body.members.length || null;
  } catch {
    return null;
  }
}
