// API を呼ぶときの共通の関数
// - ログイン中なら Firebase の ID トークンを「Authorization: Bearer ...」に付ける(API設計 1-1)
// - 画面(ブラウザ)から FastAPI の /v1/... を直接呼ぶ(講師の回答 11/16。FastAPI 側で CORS を許可する)
// - FastAPI の場所は NEXT_PUBLIC_API_BASE_URL(例 http://localhost:8000)
// - 失敗したときは、API設計 10章の共通エラー形式 { error: { code, message, details } } を読む
// - 送る中身が FormData(写真など)のときは Content-Type を付けない(ブラウザが区切りの情報つきで付ける・PR #57 えなさんの指摘③)
import { auth } from "./firebase";

export type ApiErrorBody = {
  error: { code: string; message: string; details?: { field: string; message: string }[] };
};

// API のエラーを、画面で見分けやすい形にしたもの
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: { field: string; message: string }[] = [],
  ) {
    super(message);
  }
}

export async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
): Promise<{ status: number; body: T }> {
  const token = await auth.currentUser?.getIdToken();
  const isFormData = typeof FormData !== "undefined" && init.body instanceof FormData;
  const res = await fetch(
    `${process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"}${path}`,
    {
      ...init,
      cache: "no-store",
      headers: {
        ...(isFormData ? {} : { "Content-Type": "application/json" }),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init.headers,
      },
    },
  );

  // 204(中身なし)のときは、空で返す
  const text = await res.text();
  const json: unknown = text ? JSON.parse(text) : null;

  if (!res.ok) {
    const err = (json as ApiErrorBody | null)?.error;
    throw new ApiError(
      res.status,
      err?.code ?? "UNKNOWN",
      err?.message ?? "うまくいきませんでした。もう一度お試しください",
      err?.details ?? [],
    );
  }
  return { status: res.status, body: json as T };
}
