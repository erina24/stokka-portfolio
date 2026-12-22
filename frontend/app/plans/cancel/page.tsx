// UI-012 決済後・キャンセル(/plans/cancel)
import { BillingResult } from "../BillingResult";

export default function BillingCancelPage() {
  return (
    <BillingResult
      icon="cross"
      title="お申し込みをキャンセルしました"
      lead="プランは変更されていません。"
      notice="お支払いは行われていません。"
    />
  );
}
