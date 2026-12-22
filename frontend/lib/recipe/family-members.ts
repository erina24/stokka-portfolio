import { apiFetch } from "../apiClient";
import { STOCK_API_MODE } from "../stock/api";
import type { AudienceMember } from "./audience";

// レシピ詳細で「大人1人・小学生1人」を出すための家族(GET /v1/family の members、API設計 §5-1)。
// - お試しデータ(mock)のときは、家族の情報がないので null
// - 取れなかったとき(通信の失敗など)も null にして、レシピはそのまま見られるようにする
export async function getAudienceMembers(): Promise<AudienceMember[] | null> {
  if (STOCK_API_MODE !== "api") return null;
  try {
    const res = await apiFetch<{ members: AudienceMember[] }>("/v1/family");
    return res.body.members;
  } catch {
    return null;
  }
}
