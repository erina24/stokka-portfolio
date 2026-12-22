"use client";

// UI-012 決済後・完了(/plans/success?session_id=…)
// - 画面が出ただけでは「払った」にしない。Stripe に結果を聞いて(POST …/sync)、ライトになっていたら
//   「お申し込みありがとうございます」を出す(12/5 講師のアドバイス・API設計 §8)
// - まだ反映されていなければ、少し待ってからもう一度確かめられるようにする

import { useEffect, useState } from "react";
import { auth } from "@/lib/firebase";
import { formatDate, getPlans, syncCheckout } from "@/lib/billing";
import { BillingResult } from "../BillingResult";

type State =
  | { status: "checking" }
  | { status: "done"; planName: string; until: string | null }
  | { status: "waiting" }
  | { status: "error" };

const NOTICE = "テスト用の決済です。本物のお金は動きません。";

export function SuccessSync({ sessionId }: { sessionId: string | null }) {
  const [state, setState] = useState<State>({ status: "checking" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!sessionId) return;
    let current = true;
    (async () => {
      await auth.authStateReady();
      const subscription = await syncCheckout(sessionId);
      if (!current) return;
      if (subscription.plan_code === "free") {
        setState({ status: "waiting" });
        return;
      }
      const plans = await getPlans();
      const name = plans.find((p) => p.code === subscription.plan_code)?.name ?? "有料";
      if (current)
        setState({ status: "done", planName: name, until: subscription.current_period_end });
    })().catch(() => current && setState({ status: "error" }));
    return () => {
      current = false;
    };
  }, [sessionId, attempt]);

  const retry = (
    <div className="rs-action-stack">
      <button
        type="button"
        className="rs-btn rs-btn-sub"
        onClick={() => {
          setState({ status: "checking" });
          setAttempt((n) => n + 1);
        }}
      >
        もう一度確かめる
      </button>
    </div>
  );

  if (!sessionId || state.status === "error") {
    return (
      <BillingResult
        icon="cross"
        title="お申し込みの結果を確かめられませんでした"
        lead="プランの画面で、今のプランを確かめてください。"
        notice={NOTICE}
      >
        {sessionId && retry}
      </BillingResult>
    );
  }
  if (state.status === "checking") {
    return (
      <BillingResult
        icon="check"
        title="確かめています…"
        lead="少しお待ちください。"
        notice={NOTICE}
      />
    );
  }
  if (state.status === "waiting") {
    return (
      <BillingResult
        icon="check"
        title="お申し込みを受けつけました"
        lead="プランが切りかわるまで、少し時間がかかることがあります。"
        notice={NOTICE}
      >
        {retry}
      </BillingResult>
    );
  }
  return (
    <BillingResult
      icon="check"
      title="お申し込みありがとうございます"
      lead={`${state.planName}プランになりました。${state.until ? `${formatDate(state.until)}まで使えます。` : ""}`}
      notice={NOTICE}
    />
  );
}
