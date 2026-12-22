import type { ReactNode } from "react";
import Link from "next/link";
import { Icon } from "@/app/items/Icon";
import styles from "./shared-ui.module.css";

const tabs = [
  { id: "stock", label: "ストック", icon: "package" },
  { id: "register", label: "登録", icon: "camera" },
  { id: "recipes", label: "レシピ", icon: "pot" },
  { id: "disaster", label: "災害時", icon: "calendar" },
] as const;

export type NavSection = (typeof tabs)[number]["id"];

export function BottomNav({
  current,
  destinations,
}: {
  current?: NavSection;
  destinations: Partial<Record<NavSection, string>>;
}) {
  return (
    <nav className={styles.nav} aria-label="メインメニュー">
      {tabs.map(({ id, label, icon }) => {
        const contents = (
          <>
            <Icon name={icon} size={19} />
            <span>{label}</span>
          </>
        );
        const ariaCurrent = current === id ? "page" : undefined;
        const href = destinations[id];

        return href ? (
          <Link
            key={id}
            href={href}
            className={styles.tab}
            aria-current={ariaCurrent}
            prefetch={false}
          >
            {contents}
          </Link>
        ) : (
          <span key={id} className={styles.tab} aria-disabled="true" aria-current={ariaCurrent}>
            {contents}
          </span>
        );
      })}
    </nav>
  );
}

export function AppHeader({
  homeHref,
  settingsHref,
  settingsCurrent,
}: {
  homeHref?: string;
  settingsHref?: string;
  settingsCurrent?: boolean;
}) {
  return (
    <header className={styles.header}>
      {homeHref ? (
        <Link href={homeHref} className={styles.brand} prefetch={false}>
          STOKKA
        </Link>
      ) : (
        <span className={styles.brand}>STOKKA</span>
      )}
      {settingsHref && (
        <Link
          href={settingsHref}
          className={styles.iconButton}
          aria-label="設定"
          aria-current={settingsCurrent ? "page" : undefined}
          prefetch={false}
        >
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
            <path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915" />
            <circle cx="12" cy="12" r="3" />
          </svg>
        </Link>
      )}
    </header>
  );
}

export function AppFrame({
  header,
  navigation,
  children,
}: {
  header?: ReactNode;
  navigation?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className={styles.frame}>
      {header}
      <main className={styles.content} tabIndex={0} aria-label="本文">
        {children}
      </main>
      {navigation}
    </div>
  );
}
