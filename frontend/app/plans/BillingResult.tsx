// UI-012 決済のあとの画面(完了・キャンセルで共通の形)
// - えなさんのモック(D案「決済後・完了」「決済後・キャンセル」)と画面設計 UI-012 に合わせる
// - 完了の画面が出ただけでは、決済が終わったと決めない(ゆりさんの方針・API設計 §8)
//   完了の画面は success/SuccessSync.tsx が Stripe に結果を聞いてから、出す文を決める
import Link from "next/link";
import "../items/stock.css";
import "../auth.css";
import styles from "./billing.module.css";

type Props = {
  icon: "check" | "cross";
  title: string;
  lead: string;
  notice: string;
  // 文の下・ボタンの上に足す物(もう一度確かめるボタンなど)
  children?: React.ReactNode;
};

export function BillingResult({ icon, title, lead, notice, children }: Props) {
  return (
    <div className="rs-app auth">
      <header className="rs-header">
        <Link href="/" className="rs-title">
          STOKKA
        </Link>
      </header>

      <main className="rs-main">
        <div className={styles.icon} aria-hidden="true">
          {icon === "check" ? "✓" : "×"}
        </div>
        <h1 className={`rs-h1 ${styles.title}`}>{title}</h1>
        <p className={`rs-lead ${styles.lead}`}>{lead}</p>
        <p className={styles.notice} role="status">
          {notice}
        </p>
        {children}
        <div className="rs-action-stack">
          <Link href="/items" className="rs-btn">
            備蓄一覧へ
          </Link>
          <Link href="/plans" className="rs-btn rs-btn-sub">
            プランを見る
          </Link>
        </div>
      </main>
    </div>
  );
}
