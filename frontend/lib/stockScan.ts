import { ApiError, apiFetch } from "./apiClient";

export type ScanCandidate = {
  name: string | null;
  category_major_code: string | null;
  category_major_custom: string | null;
  category_minor_code: string | null;
  quantity_type: "count" | "bulk" | null;
  quantity: number | null;
  unit_code: string | null;
  expires_on: string | null;
  expiry_precision: "day" | "month" | null;
  expiry_type: "best_before" | "use_by" | null;
};

export type CandidateField = keyof ScanCandidate;

export type ScanResponse =
  | {
      status: "needs_review";
      candidate: ScanCandidate;
      review_fields: CandidateField[];
      message: string;
    }
  | { status: "unreadable"; candidate: null; review_fields: []; message: string };

export async function scanStockPhotos(photos: FormData): Promise<ScanResponse> {
  const response = await apiFetch<ScanResponse>("/v1/stocks/scan", {
    method: "POST",
    body: photos,
  });
  return response.body;
}

export function scanErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 413 && error.code === "PAYLOAD_TOO_LARGE") {
      return "写真は1枚20MBまでです。";
    }
    if (
      error.code === "OPENROUTER_ERROR" ||
      error.code === "OPENROUTER_UNAVAILABLE" ||
      error.code === "INVALID_AI_RESPONSE"
    ) {
      return "読み取りAIでエラーが発生しました。再試行するか、手入力してください。";
    }
    return error.message;
  }
  return "写真を読み取れませんでした。再試行するか、手入力してください。";
}
