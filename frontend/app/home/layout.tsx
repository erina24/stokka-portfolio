import type { Metadata } from "next";
import ItemsLayout from "../items/layout";

export const metadata: Metadata = { title: "ホーム | STOKKA" };

// ログインが必要なので、在庫と同じ枠(StockShell)で包む
export default function HomeLayout({ children }: { children: React.ReactNode }) {
  return <ItemsLayout>{children}</ItemsLayout>;
}
