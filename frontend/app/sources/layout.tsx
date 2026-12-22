import type { Metadata } from "next";
import Link from "next/link";
import "../items/stock.css";

export const metadata: Metadata = { title: "情報の出典 | STOKKA" };

// 情報の出典は、ログインしていなくても見られる(画面設計 UI-014)
// なので、ログインを確かめる在庫の枠(items/layout)は使わず、上のアプリ名だけ出す
export default function SourcesLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="rs-app">
      <header className="rs-header">
        <Link href="/" className="rs-title">
          STOKKA
        </Link>
      </header>
      <main className="rs-main">{children}</main>
    </div>
  );
}
