import type { Metadata } from "next";
import { ItemsFrame } from "./ItemsFrame";
import { StockShell } from "./StockShell";

export const metadata: Metadata = {
  title: "ストック | STOKKA",
  description: "家にある食品と期限を管理します。",
};

export default function ItemsLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <ItemsFrame legacy={<StockShell>{children}</StockShell>}>{children}</ItemsFrame>;
}
