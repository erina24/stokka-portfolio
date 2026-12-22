import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { ThreeDayPreview } from "./ThreeDayPreview";

export const metadata: Metadata = { title: "災害時のメニュー | STOKKA" };

export default async function ThreeDayPage({
  searchParams,
}: {
  searchParams: Promise<{ preview?: string | string[] }>;
}) {
  const apiMode = process.env.NEXT_PUBLIC_STOCK_API === "api";
  if (apiMode) return <ThreeDayPreview apiMode />;
  if (process.env.NODE_ENV !== "development") notFound();
  const { preview } = await searchParams;
  const scenario = typeof preview === "string" ? preview : undefined;
  return <ThreeDayPreview key={scenario} scenario={scenario} />;
}
