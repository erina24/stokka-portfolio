import { ApiError, apiFetch } from "./apiClient";
import { ShoppingError, type ShoppingList, type ShoppingListSource } from "./shopping-list";

const shoppingPath = "/v1/shopping-lists";

async function request(path: string, init: RequestInit): Promise<ShoppingList> {
  try {
    return (await apiFetch<ShoppingList>(path, init)).body;
  } catch (error) {
    if (!(error instanceof ApiError)) throw new ShoppingError("network");
    const { status, code } = error;
    if (status === 401) throw new ShoppingError("UNAUTHORIZED");
    if (status === 422) throw new ShoppingError("VALIDATION_ERROR");
    if (status === 403 && code === "PAID_FEATURE_REQUIRED") throw new ShoppingError(code);
    if (status === 404 && code === "ACCOUNT_NOT_INITIALIZED") throw new ShoppingError(code);
    if (status === 409 && code === "FAMILY_NOT_CONFIGURED") throw new ShoppingError(code);
    if (status === 503 && code === "AUTH_SERVICE_UNAVAILABLE") throw new ShoppingError(code);
    throw new ShoppingError("INTERNAL_SERVER_ERROR");
  }
}

export const shoppingListApi: ShoppingListSource = {
  get: (days) => request(`${shoppingPath}?days=${days}`, { method: "GET" }),
  calculate: (days) => request(shoppingPath, { method: "POST", body: JSON.stringify({ days }) }),
};
