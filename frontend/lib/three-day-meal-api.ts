import { ApiError, apiFetch } from "./apiClient";
import {
  ThreeDayError,
  isAgeGroupCounts,
  type MealMode,
  type ThreeDayErrorCode,
  type ThreeDayPlan,
} from "./three-day-meal";

const errorStatuses = {
  AUTH_SERVICE_UNAVAILABLE: 503,
  ACCOUNT_NOT_INITIALIZED: 404,
  FAMILY_NOT_CONFIGURED: 409,
  RECIPE_RESERVATION_EXPIRED: 409,
  STOCK_CONFLICT: 409,
  RECIPE_LIMIT_EXCEEDED: 429,
  RECIPE_SLOT_BUSY: 429,
  AI_OUTPUT_INVALID: 502,
  AI_SERVICE_UNAVAILABLE: 503,
  MEAL_AGENT_DISABLED: 503,
  MEAL_AGENT_NOT_READY: 503,
} as const satisfies Partial<Record<ThreeDayErrorCode, number>>;

function errorCode(error: unknown): ThreeDayErrorCode {
  if (!(error instanceof ApiError)) return "network";
  if (error.status === 401) return "UNAUTHORIZED";
  if (error.status === 504) return "timeout";
  if (Object.hasOwn(errorStatuses, error.code)) {
    const code = error.code as keyof typeof errorStatuses;
    if (errorStatuses[code] === error.status) return code;
  }
  return "request_failed";
}

export async function generateThreeDayPlan(mode: MealMode): Promise<ThreeDayPlan> {
  let plan: ThreeDayPlan;
  try {
    ({ body: plan } = await apiFetch<ThreeDayPlan>("/v1/meal-plans", {
      method: "POST",
      body: JSON.stringify({ mode, days: 3 }),
    }));
  } catch (error) {
    throw new ThreeDayError(errorCode(error));
  }
  if (
    plan?.mode !== mode ||
    !Array.isArray(plan.shortages) ||
    !plan.shortages.every(
      (item) => typeof item?.message === "string" && item.message.trim().length > 0,
    ) ||
    !Array.isArray(plan.meals) ||
    !plan.meals.every(
      (meal) =>
        isAgeGroupCounts(meal?.age_group_counts) &&
        Array.isArray(meal.alternatives) &&
        meal.alternatives.every((alternative) => isAgeGroupCounts(alternative?.age_group_counts)),
    )
  ) {
    throw new ThreeDayError("request_failed");
  }
  return plan;
}
