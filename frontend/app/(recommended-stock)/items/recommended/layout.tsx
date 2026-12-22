import type { Metadata } from "next";
import type { ReactNode } from "react";
import { ExistingScreenFrame } from "@/app/ExistingScreenFrame";

export const metadata: Metadata = { title: "おすすめの備蓄 | STOKKA" };

export default function RecommendedStockLayout({ children }: { children: ReactNode }) {
  return <ExistingScreenFrame>{children}</ExistingScreenFrame>;
}
