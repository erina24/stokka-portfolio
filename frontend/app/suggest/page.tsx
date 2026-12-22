import { notFound } from "next/navigation";
import { TodayMealPreview } from "./TodayMealPreview";

export default async function TodayMealPage({
  searchParams,
}: {
  searchParams: Promise<{ preview?: string | string[] }>;
}) {
  const apiMode = process.env.NEXT_PUBLIC_STOCK_API === "api";
  if (!apiMode && process.env.NODE_ENV !== "development") notFound();
  const { preview } = await searchParams;
  const scenario = !apiMode && typeof preview === "string" ? preview : undefined;
  return <TodayMealPreview key={scenario} scenario={scenario} apiMode={apiMode} />;
}
