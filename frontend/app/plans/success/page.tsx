// UI-012 決済後・完了(/plans/success?session_id=…)。Stripe が session_id を付けて戻してくれる
import { SuccessSync } from "./SuccessSync";

export default async function BillingSuccessPage({
  searchParams,
}: {
  searchParams: Promise<{ session_id?: string | string[] }>;
}) {
  const { session_id: sessionId } = await searchParams;
  return <SuccessSync sessionId={typeof sessionId === "string" ? sessionId : null} />;
}
