import { ApiError, apiFetch } from "./apiClient";
import { isAgeGroupCounts, type TodayMealError, type TodayMealResponse } from "./today-meal";

export async function generateTodayMeal(): Promise<TodayMealResponse> {
  const { body } = await apiFetch<TodayMealResponse>("/v1/meal-suggestions", {
    method: "POST",
    body: JSON.stringify({ max_results: 3 }),
  });
  if (
    !Array.isArray(body?.suggestions) ||
    !body.suggestions.every(
      (suggestion) =>
        isAgeGroupCounts(suggestion?.age_group_counts) &&
        Array.isArray(suggestion.alternatives) &&
        suggestion.alternatives.every((alternative) =>
          isAgeGroupCounts(alternative?.age_group_counts),
        ),
    )
  ) {
    throw new ApiError(502, "AI_OUTPUT_INVALID", "Invalid meal audience");
  }
  return body;
}

const errorStatus = {
  UNAUTHORIZED: 401,
  ACCOUNT_NOT_INITIALIZED: 404,
  FAMILY_NOT_CONFIGURED: 409,
  RECIPE_RESERVATION_EXPIRED: 409,
  STOCK_CONFLICT: 409,
  RECIPE_LIMIT_EXCEEDED: 429,
  RECIPE_SLOT_BUSY: 429,
  AI_OUTPUT_INVALID: 502,
  AUTH_SERVICE_UNAVAILABLE: 503,
  AI_SERVICE_UNAVAILABLE: 503,
} as const;

export function todayMealApiError(error: unknown): TodayMealError {
  if (!(error instanceof ApiError)) return "network";
  if (error.status === 504 && error.code === "AI_SERVICE_UNAVAILABLE") return "timeout";
  if (Object.hasOwn(errorStatus, error.code)) {
    const code = error.code as keyof typeof errorStatus;
    if (errorStatus[code] === error.status) return code;
  }
  return "unknown";
}
