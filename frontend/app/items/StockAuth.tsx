"use client";

import { usePathname, useRouter } from "next/navigation";
import { Fragment, useEffect } from "react";
import { SETUP_ERROR_MESSAGE, useAuth } from "@/hooks/useAuth";
import { STOCK_API_MODE } from "@/lib/stock/api";

// 在庫の画面のログイン確認。
// - お試しデータ(mock)のときは、ログインなしでそのまま見られる
// - API につなぐ(api)ときは、ログインしていなければ UI-001 ログインへ
// - ログインしたが家族の条件がまだなら UI-004 家族の条件へ(画面設計 4-2・components/AuthGate.tsx と同じ決まり)
type AuthProps = { children: React.ReactNode; allowIncompleteFamily?: boolean };

export function StockAuth({ children, allowIncompleteFamily }: AuthProps) {
  if (STOCK_API_MODE === "mock") return <>{children}</>;
  return <SignedIn allowIncompleteFamily={allowIncompleteFamily}>{children}</SignedIn>;
}

function SignedIn({ children, allowIncompleteFamily }: AuthProps) {
  const state = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (state.status === "signedOut") router.replace("/login");
    if (
      !allowIncompleteFamily &&
      state.status === "ready" &&
      !state.me.family_setup_complete &&
      pathname !== "/family"
    ) {
      router.replace("/family");
    }
  }, [state, router, pathname, allowIncompleteFamily]);

  if (state.status === "loading" || state.status === "signedOut") {
    return <p className="rs-loading">読みこみ中…</p>;
  }
  if (state.status === "error") {
    return (
      <div className="rs-message" role="alert">
        <p>{allowIncompleteFamily ? SETUP_ERROR_MESSAGE : state.message}</p>
        <button type="button" className="rs-btn" onClick={() => window.location.reload()}>
          再読み込み
        </button>
      </div>
    );
  }
  return allowIncompleteFamily ? (
    <Fragment key={`${state.user.uid}:${state.me.household_id}`}>{children}</Fragment>
  ) : (
    <>{children}</>
  );
}
