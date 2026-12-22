import Link from "next/link";
import type { ReactNode } from "react";
import shared from "@/components/shared-ui/shared-ui.module.css";
import styles from "./auth-screen.module.css";

export function AuthScreen({
  backHref,
  title,
  description,
  children,
}: {
  backHref: "/" | "/login";
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <div className={`${shared.scope} ${styles.screen}`}>
      <header className={styles.header}>
        <Link href="/" className={styles.brand}>
          STOKKA
        </Link>
      </header>
      <main className={styles.content}>
        <Link href={backHref} className={styles.back}>
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.65"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            focusable="false"
          >
            <path d="m12 19-7-7 7-7M5 12h14" />
          </svg>
          戻る
        </Link>
        <h1>{title}</h1>
        <p className={styles.lead}>{description}</p>
        {children}
      </main>
    </div>
  );
}
