import Link from "next/link";
import { STOCK_API_MODE } from "@/lib/stock/api";
import { Icon } from "./Icon";
import { ItemsTabs } from "./ItemsTabs";
import { LogoutButton } from "./LogoutButton";
import styles from "./logout.module.css";
import { StockAuth } from "./StockAuth";
import "./stock.css";

export function StockShell({
  children,
  section = "items",
  allowIncompleteFamily = false,
}: {
  children: React.ReactNode;
  section?: "items" | "settings";
  allowIncompleteFamily?: boolean;
}) {
  return (
    <div className="rs-app">
      <header className={`rs-header ${STOCK_API_MODE === "api" ? styles.header : ""}`}>
        <Link href="/items" className="rs-title">
          STOKKA
        </Link>
        <div className="rs-header-actions">
          {STOCK_API_MODE === "mock" && (
            <span className="rs-mock" title="API につなぐまでは、このブラウザだけに保存します">
              お試しデータ
            </span>
          )}
          {STOCK_API_MODE === "api" ? (
            <Link href="/items/new/photo" className="rs-photo-btn">
              <Icon name="camera" size={15} />
              写真で登録
            </Link>
          ) : (
            <button type="button" className="rs-photo-btn" disabled title="準備中">
              <Icon name="camera" size={15} />
              写真で登録
            </button>
          )}
          {STOCK_API_MODE === "api" && <LogoutButton />}
          <Link
            href="/settings"
            className="rs-settings-btn"
            aria-label="設定"
            aria-current={section === "settings" ? "page" : undefined}
          >
            <Icon name="settings" size={19} />
          </Link>
        </div>
      </header>

      <main className="rs-main">
        <StockAuth allowIncompleteFamily={allowIncompleteFamily}>{children}</StockAuth>
      </main>

      <ItemsTabs />
    </div>
  );
}
