// UI-011 プラン選択(/plans)。ログインが必要なので、設定と同じ共通の枠(ヘッダー・下のタブ)で包む
// (/plans/success・cancel は自分の枠を持つので、ここは layout ではなく page で包む)
import type { Metadata } from "next";
import { ExistingScreenFrame } from "../ExistingScreenFrame";
import { PlanSelection } from "./PlanSelection";

export const metadata: Metadata = { title: "プランと利用状況 | STOKKA" };

export default function PlansPage() {
  return (
    <ExistingScreenFrame settingsCurrent>
      <PlanSelection />
    </ExistingScreenFrame>
  );
}
