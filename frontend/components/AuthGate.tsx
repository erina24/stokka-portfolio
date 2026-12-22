// ログインが必要な画面を包むガード(画面設計 4-2「入れない画面に入ったとき」)
// - ログインしていない → UI-001 ログインへ
// - ログインしたが家族の条件がまだ → UI-004 家族の条件へ
// 使い方:在庫一覧などの画面で <AuthGate>…</AuthGate> と包む
"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "../hooks/useAuth";

export function AuthGate({ children }: { children: React.ReactNode }) {
  const state = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (state.status === "signedOut") router.replace("/login");
    if (state.status === "ready" && !state.me.family_setup_complete && pathname !== "/family") {
      router.replace("/family");
    }
  }, [state, router, pathname]);

  if (state.status === "loading" || state.status === "signedOut") return <p>読みこみ中…</p>;
  if (state.status === "error") {
    return (
      <div role="alert">
        <p>{state.message}</p>
        <button type="button" onClick={() => window.location.reload()}>
          再読み込み
        </button>
      </div>
    );
  }
  return <>{children}</>;
}
