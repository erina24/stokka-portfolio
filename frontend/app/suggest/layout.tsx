import type { Metadata } from "next";
import { ExistingScreenFrame } from "../ExistingScreenFrame";

export const metadata: Metadata = { title: "今日のごはん | STOKKA" };

export default function SuggestLayout({ children }: { children: React.ReactNode }) {
  return <ExistingScreenFrame>{children}</ExistingScreenFrame>;
}
