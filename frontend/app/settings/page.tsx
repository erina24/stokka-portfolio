import Link from "next/link";
import { STOCK_API_MODE } from "@/lib/stock/api";
import { Icon } from "../items/Icon";
import { LogoutButton } from "../items/LogoutButton";
import { SavedToast } from "./SavedToast";
import styles from "./settings.module.css";

const links = [
  { label: "家族設定", icon: "users", href: "/family" },
  { label: "プランと利用状況", icon: "creditCard", href: "/plans" },
  { label: "情報の出典", icon: "help", href: "/sources" },
] as const;

export default function SettingsPage() {
  return (
    <div className={styles.page}>
      <h1>設定</h1>
      <p className={styles.lead}>家族の備えを整える。</p>
      <div className={styles.menu}>
        {links.map(({ label, icon, href }) => (
          <Link key={label} href={href} className={styles.row}>
            <Icon name={icon} />
            <span>{label}</span>
            <Icon name="chevronRight" />
          </Link>
        ))}
        {STOCK_API_MODE === "api" && (
          <LogoutButton className={styles.row}>
            <svg
              width="20"
              height="20"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.65"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              focusable="false"
            >
              <path d="m16 17 5-5-5-5M21 12H9M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
            </svg>
            <span>ログアウト</span>
            <Icon name="chevronRight" />
          </LogoutButton>
        )}
      </div>
      <SavedToast />
    </div>
  );
}
