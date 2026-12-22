import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { ExistingScreenFrame } from "../ExistingScreenFrame";
import { ShoppingListPreview } from "./ShoppingListPreview";

export const metadata: Metadata = { title: "お買い物リスト | STOKKA" };

export default async function ShoppingListPage({
  searchParams,
}: {
  searchParams: Promise<{ preview?: string | string[] }>;
}) {
  if (process.env.NEXT_PUBLIC_STOCK_API === "api") {
    return (
      <ExistingScreenFrame allowIncompleteFamily>
        <ShoppingListPreview apiMode />
      </ExistingScreenFrame>
    );
  }
  if (process.env.NODE_ENV !== "development") notFound();
  const { preview } = await searchParams;
  const scenario = typeof preview === "string" ? preview : undefined;
  return (
    <ExistingScreenFrame>
      <ShoppingListPreview key={scenario} scenario={scenario} />
    </ExistingScreenFrame>
  );
}
