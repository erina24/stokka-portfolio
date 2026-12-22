import type { Metadata } from "next";
import { ExistingScreenFrame } from "../ExistingScreenFrame";

export const metadata: Metadata = { title: "家族設定 | STOKKA" };

// 家族の条件も、ほかの画面と同じ共通ヘッダー・下タブ(#218・#219・#220)を使う
export default function FamilyLayout({ children }: { children: React.ReactNode }) {
  return <ExistingScreenFrame>{children}</ExistingScreenFrame>;
}
