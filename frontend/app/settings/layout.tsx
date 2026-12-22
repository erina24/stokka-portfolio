import type { Metadata } from "next";
import { ExistingScreenFrame } from "../ExistingScreenFrame";

export const metadata: Metadata = { title: "設定 | STOKKA" };

export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  return <ExistingScreenFrame settingsCurrent>{children}</ExistingScreenFrame>;
}
