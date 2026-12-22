// 決済の API(#125)を画面から呼ぶための型と関数(API設計 §8)
// - 値段・プランはサーバーの値だけを使う(画面で値段を書かない)
import { apiFetch } from "./apiClient";
import type { Usage } from "./usage";

export type BillingPlan = {
  code: string;
  name: string;
  monthly_price_yen: number;
  monthly_photo_limit: number;
  monthly_recipe_limit: number;
  can_checkout: boolean; // 支払いボタンを押せるか(無料・鍵がない・値段の ID がない ときは false)
};

export type Subscription = {
  plan_code: string;
  is_trial: boolean;
  trial_ends_at: string;
  trial_days_left: number;
  paid_features_enabled: boolean;
  current_period_end: string | null;
  billing_available: boolean;
  // 解約が決まっている(期限の日に終わる)か(#40)
  cancel_at_period_end: boolean;
};

export async function getPlans(): Promise<BillingPlan[]> {
  return (await apiFetch<{ plans: BillingPlan[] }>("/v1/billing/plans")).body.plans;
}

export async function getSubscription(): Promise<Subscription> {
  return (await apiFetch<Subscription>("/v1/billing/subscription")).body;
}

// 今月の利用(写真の読み取り・レシピの提案の回数・#157)
export async function getUsage(): Promise<Usage> {
  return (await apiFetch<Usage>("/v1/billing/usage")).body;
}

// Stripe の支払い画面の URL をもらう(家庭の ID はサーバーがトークンから決める)
export async function createCheckout(planCode: string): Promise<string> {
  const { body } = await apiFetch<{ checkout_url: string }>("/v1/billing/checkout-sessions", {
    method: "POST",
    body: JSON.stringify({ plan_code: planCode }),
  });
  return body.checkout_url;
}

// 支払いのあと:Stripe に結果を聞いて反映し、今の契約を返す(12/5 講師のアドバイス)
export async function syncCheckout(sessionId: string): Promise<Subscription> {
  const path = `/v1/billing/checkout-sessions/${encodeURIComponent(sessionId)}/sync`;
  return (await apiFetch<Subscription>(path, { method: "POST" })).body;
}

// 解約:Stripe のカスタマーポータルの「解約」の画面の URL をもらう。確定すると /plans?from=portal に戻る(#40)
export async function openCancel(): Promise<string> {
  const { body } = await apiFetch<{ portal_url: string }>("/v1/billing/portal-sessions", {
    method: "POST",
  });
  return body.portal_url;
}

// 解約の取り消し:期限の日のあとも続けるようにして、今の契約を返す(#40)
export async function resumeSubscription(): Promise<Subscription> {
  return (await apiFetch<Subscription>("/v1/billing/subscription/resume", { method: "POST" })).body;
}

// ポータルから戻ったとき:Stripe に契約の中身を聞いて反映し、今の契約を返す(#40)
export async function syncSubscription(): Promise<Subscription> {
  return (await apiFetch<Subscription>("/v1/billing/subscription/sync", { method: "POST" })).body;
}

// 「2026年12月31日」の形(日本時間)
export function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString("ja-JP", {
    timeZone: "Asia/Tokyo",
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}
