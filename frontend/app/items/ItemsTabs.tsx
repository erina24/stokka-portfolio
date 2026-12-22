"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Icon } from "./Icon";

export function ItemsTabs() {
  const pathname = usePathname();
  // レシピ詳細(/recipes/…)は今日のごはんから開くので、「ごはん」を選んでいる形にする(モック v1.0)
  const onMeal = pathname === "/suggest" || pathname.startsWith("/recipes/");
  const onStock = pathname === "/items" || pathname.startsWith("/items/");
  return (
    <nav className="rs-tabs" aria-label="画面の切り替え">
      {/* ホームのタブは、画面設計 v0.7 でホームの画面がなくなったので外した(12/16) */}
      <Link
        href="/items"
        className={onStock ? "rs-tab active" : "rs-tab"}
        aria-current={onStock ? "page" : undefined}
      >
        <Icon name="package" size={19} />
        在庫
      </Link>
      {process.env.NEXT_PUBLIC_STOCK_API === "api" || process.env.NODE_ENV === "development" ? (
        <Link
          href="/suggest"
          className={onMeal ? "rs-tab active" : "rs-tab"}
          aria-current={onMeal ? "page" : undefined}
        >
          <Icon name="pot" size={19} />
          ごはん
        </Link>
      ) : (
        <span className="rs-tab disabled" aria-disabled="true" title="準備中">
          <Icon name="pot" size={19} />
          提案
        </span>
      )}
      {process.env.NODE_ENV === "development" || process.env.NEXT_PUBLIC_STOCK_API === "api" ? (
        <Link
          href="/suggest/3days"
          className={pathname === "/suggest/3days" ? "rs-tab active" : "rs-tab"}
          aria-current={pathname === "/suggest/3days" ? "page" : undefined}
        >
          <Icon name="calendar" size={19} />
          3日分
        </Link>
      ) : (
        <span className="rs-tab disabled" aria-disabled="true" title="準備中">
          <Icon name="calendar" size={19} />
          3日分
        </span>
      )}
    </nav>
  );
}
