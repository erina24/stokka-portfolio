"use client";

// UI-011 プラン選択・申し込み確認(#40)
// - 最新モック(全画面改善案 v1.0)に合わせる:見出し「プランと利用状況」、ライト → 無料の順
// - 値段・回数はサーバー(GET /v1/billing/plans)の値を出す。画面に数字を書かない
// - 申しこむ → 確認(プラン名・料金・自動更新・解約・返金)→ Stripe の支払い画面(テストモード)
// - 解約の条件は確認の画面にだけ出す(カードに同じ文を重ねない・講師の指摘)
// - 「今月の利用回数」は開いて見る形。回数の API が失敗しても、枠を出さないだけにする

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/shared-ui/primitives";
import { auth } from "@/lib/firebase";
import {
  createCheckout,
  formatDate,
  getPlans,
  getSubscription,
  getUsage,
  openCancel,
  resumeSubscription,
  syncSubscription,
  type BillingPlan,
  type Subscription,
} from "@/lib/billing";
import { trialPlanNote, usageLines, type Usage } from "@/lib/usage";
import { Icon } from "../items/Icon";
import styles from "./plans.module.css";

type Load =
  | { status: "loading" }
  | { status: "error" }
  | { status: "ready"; plans: BillingPlan[]; subscription: Subscription; usage: Usage | null };

// 解約の条件(12/9 ひとみの文)。確認の画面で、モックの3つの見出しに分けて出す
const TERMS = [
  { head: "自動更新", body: "このプランは毎月自動で更新されます。" },
  { head: "解約", body: "いつでも解約できます。解約しても、お支払いした月の終わりまで使えます。" },
  { head: "返金", body: "途中で解約しても返金はありません。" },
];

function CheckIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}

// 有料プランのカード(モックのライトプラン)
function PaidPlanCard({
  plan,
  inUse,
  periodEnd,
  canceling,
  moving,
  onApply,
  onCancel,
  onResume,
}: {
  plan: BillingPlan;
  inUse: boolean;
  periodEnd: string | null;
  canceling: boolean;
  moving: boolean;
  onApply: () => void;
  onCancel: () => void;
  onResume: () => void;
}) {
  return (
    <section className={styles.paid} aria-labelledby={`plan-${plan.code}`}>
      <p className={styles.ribbon}>
        <CheckIcon />
        毎日の備えを、もっと便利に
      </p>
      <div className={styles.planHead}>
        <h2 id={`plan-${plan.code}`}>{plan.name}プラン</h2>
        {inUse && <span className={styles.tag}>ご利用中</span>}
      </div>
      <p className={styles.price}>
        月額<strong>{plan.monthly_price_yen}</strong>円
      </p>
      <p className={styles.catch}>買い足しも、食品の整理もスムーズに。</p>

      <div className={styles.feature}>
        <Icon name="basket" />
        <div>
          <h3>お買い物リストを作成・更新</h3>
          <p>
            家族に必要な量と比べて、
            <strong className={styles.point}>足りない食品がひと目でわかる。</strong>
          </p>
        </div>
      </div>
      <div className={styles.feature}>
        <Icon name="package" />
        <div>
          <h3>用途タグを付けて整理</h3>
          <p>
            「子ども用」「体調不良のとき」など、
            <strong className={styles.point}>使いたい場面でまとめられる。</strong>
          </p>
        </div>
      </div>

      <div className={styles.counts}>
        <div>
          <p className={styles.countLabel}>
            <Icon name="camera" size={16} />
            写真の読み取り
          </p>
          <p className={styles.countValue}>月{plan.monthly_photo_limit}回</p>
        </div>
        <div>
          <p className={styles.countLabel}>
            <Icon name="pot" size={16} />
            レシピの提案
          </p>
          <p className={styles.countValue}>月{plan.monthly_recipe_limit}回</p>
        </div>
      </div>

      {/* 自動更新なので「次の更新日」。解約が決まっているときだけ「〇まで使えます」(12/14 ひとみ・#40) */}
      {inUse ? (
        <>
          {periodEnd && (
            <p className="rs-hint">
              {canceling
                ? `${periodEnd}まで使えます(更新はされません)。`
                : `次の更新日:${periodEnd}`}
            </p>
          )}
          {/* 解約は Stripe のカスタマーポータルの解約の画面へ(確定すると自動で戻る)。取り消しはアプリから(12/15) */}
          <Button variant="secondary" disabled={moving} onClick={canceling ? onResume : onCancel}>
            {moving ? "処理中…" : canceling ? "解約を取り消す" : "解約する"}
          </Button>
        </>
      ) : (
        <Button disabled={!plan.can_checkout} onClick={onApply}>
          {plan.can_checkout ? `${plan.name}プランを申し込む` : "今は申し込めません"}
        </Button>
      )}
    </section>
  );
}

export function PlanSelection() {
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [confirming, setConfirming] = useState<BillingPlan | null>(null);
  const [moving, setMoving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    (async () => {
      await auth.authStateReady();
      // ポータルから戻ったとき(/plans?from=portal)は、Stripe に契約の中身を聞き直す。失敗したら今の状態を出す(#40)
      const fromPortal = new URLSearchParams(window.location.search).get("from") === "portal";
      if (fromPortal) window.history.replaceState(null, "", "/plans");
      const readSubscription = fromPortal
        ? syncSubscription().catch(() => getSubscription())
        : getSubscription();
      // 回数は、失敗しても null にして、プランの表示は続ける
      const [plans, subscription, usage] = await Promise.all([
        getPlans(),
        readSubscription,
        getUsage().catch(() => null),
      ]);
      if (current) setLoad({ status: "ready", plans, subscription, usage });
    })().catch(() => current && setLoad({ status: "error" }));
    return () => {
      current = false;
    };
  }, [attempt]);

  if (load.status === "loading") return <p className="rs-loading">読みこみ中…</p>;
  if (load.status === "error") {
    return (
      <div className="rs-message" role="alert">
        <p>うまくいきませんでした。もう一度お試しください</p>
        <Button onClick={() => setAttempt((n) => n + 1)}>再読み込み</Button>
      </div>
    );
  }

  const { plans, subscription, usage } = load;
  const trialEnd = formatDate(subscription.trial_ends_at);
  // 有料のプランを先に(モックの順:ライト → 無料)
  const paidPlans = plans.filter((plan) => plan.monthly_price_yen > 0);
  const freePlans = plans.filter((plan) => plan.monthly_price_yen === 0);
  const periodEnd = subscription.current_period_end
    ? formatDate(subscription.current_period_end)
    : null;

  async function goToCancel() {
    if (moving) return;
    setMoving(true);
    setProblem(null);
    try {
      // Stripe の解約の画面へ移る(解約を確定すると /plans?from=portal に戻る)
      window.location.href = await openCancel();
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "うまくいきませんでした");
      setMoving(false);
    }
  }

  async function cancelUndo() {
    if (moving) return;
    setMoving(true);
    setProblem(null);
    try {
      // 取り消したら、その場で「次の更新日」の表示にもどす
      const next = await resumeSubscription();
      setLoad({ status: "ready", plans, subscription: next, usage });
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "うまくいきませんでした");
    } finally {
      setMoving(false);
    }
  }

  async function goToStripe(plan: BillingPlan) {
    if (moving) return;
    setMoving(true);
    setProblem(null);
    try {
      // Stripe の支払い画面へ移る(戻ってくるのは /plans/success か /plans/cancel)
      window.location.href = await createCheckout(plan.code);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "うまくいきませんでした");
      setMoving(false);
    }
  }

  return (
    <div className={styles.page}>
      {/* モックの「← 戻る」。プランの画面へは設定から入るので、設定へ戻る(#245 えなさん) */}
      <Link href="/settings" className={`rs-back ${styles.back}`}>
        <Icon name="back" size={16} />
        戻る
      </Link>
      <h1 className={`rs-h1 ${styles.title}`}>
        <Icon name="creditCard" size={22} />
        プランと利用状況
      </h1>
      <p className="rs-lead">備えを、もっと続けやすく。</p>

      {subscription.is_trial && (
        <div className={styles.trial}>
          <p className={styles.trialHead}>
            お試し期間:残り{subscription.trial_days_left}日({trialEnd}まで)。
          </p>
          <p>{trialPlanNote(usage)}</p>
        </div>
      )}

      {usage && (
        <details className={styles.usage}>
          <summary>今月の利用回数</summary>
          <p>
            {usageLines(usage)
              .map(({ label, count }) => `${label} ${count}回`)
              .join("/")}
          </p>
        </details>
      )}

      {paidPlans.map((plan) => (
        <PaidPlanCard
          key={plan.code}
          plan={plan}
          inUse={plan.code === subscription.plan_code}
          periodEnd={periodEnd}
          canceling={subscription.cancel_at_period_end}
          moving={moving}
          onApply={() => setConfirming(plan)}
          onCancel={goToCancel}
          onResume={cancelUndo}
        />
      ))}
      {/* 解約・取り消しができなかったとき(申し込みの確認画面のエラーは、確認画面の中に出す) */}
      {problem && !confirming && (
        <p className="rs-error" role="alert">
          {problem}
        </p>
      )}

      {freePlans.map((plan) => (
        <section key={plan.code} className={styles.free} aria-labelledby={`plan-${plan.code}`}>
          <div className={styles.planHead}>
            <h2 id={`plan-${plan.code}`}>無料プラン</h2>
            {plan.code === subscription.plan_code && <span className={styles.tag}>ご利用中</span>}
          </div>
          <p>手入力でのストック管理を続けられます。</p>
          <p className={styles.muted}>
            写真 月{plan.monthly_photo_limit}回・レシピ提案 月{plan.monthly_recipe_limit}回
          </p>
        </section>
      ))}

      <p className="rs-hint">写真の回数を使い切っても、手入力で登録できます。</p>
      <p className="rs-hint">
        家族みんなで備えられるプランも、これから増える予定です。お楽しみに。
      </p>
      <p className={styles.testNote}>テスト用の決済画面です。本物のお金は動きません。</p>

      {confirming && (
        <div className="rs-dialog-back">
          <div
            className={`rs-dialog ${styles.dialog}`}
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-title"
          >
            <h2 id="confirm-title">{confirming.name}プランを申し込みますか?</h2>
            <p className={styles.dialogPrice}>月額{confirming.monthly_price_yen}円</p>
            <p>
              <strong>お買い物リストの作成・更新、用途タグの追加・変更</strong>が使えます。
            </p>
            <dl className={styles.terms}>
              {TERMS.map(({ head, body }) => (
                <div key={head}>
                  <dt>{head}</dt>
                  <dd>{body}</dd>
                </div>
              ))}
            </dl>
            {problem && <p className="rs-error">{problem}</p>}
            <div className={styles.dialogActions}>
              <Button variant="secondary" disabled={moving} onClick={() => setConfirming(null)}>
                戻る
              </Button>
              <Button disabled={moving} onClick={() => goToStripe(confirming)}>
                {moving ? "移動中…" : "支払い画面へ進む"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
