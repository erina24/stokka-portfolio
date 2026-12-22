"use client";

import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { AppFrame, AppHeader, BottomNav } from "@/components/shared-ui/navigation";
import type { NavSection } from "@/components/shared-ui/navigation";
import { STOCK_API_MODE } from "@/lib/stock/api";
import { StockAuth } from "./items/StockAuth";
import "./items/stock.css";
import styles from "./existing-screen-frame.module.css";

function sectionForPath(pathname: string): NavSection | undefined {
  const inSection = (base: string) => pathname === base || pathname.startsWith(base + "/");
  if (inSection("/items/new") || inSection("/items/templates")) return "register";
  if (inSection("/items") || pathname === "/shopping-list") return "stock";
  if (inSection("/suggest/3days")) return "disaster";
  if (inSection("/suggest") || inSection("/recipes")) return "recipes";
}

export function ExistingScreenFrame({
  children,
  settingsCurrent = false,
  allowIncompleteFamily = false,
  current,
}: {
  children: ReactNode;
  settingsCurrent?: boolean;
  allowIncompleteFamily?: boolean;
  // 開いた元で下のタブを決めたいとき(例: 災害時のメニューから開いたレシピ詳細 →「災害時」)
  current?: NavSection;
}) {
  const pathname = usePathname();
  const apiMode = STOCK_API_MODE === "api";
  const mealsAvailable = apiMode || process.env.NODE_ENV === "development";

  return (
    <div className={`rs-app ${styles.shell}`}>
      <AppFrame
        header={
          <AppHeader homeHref="/items" settingsHref="/settings" settingsCurrent={settingsCurrent} />
        }
        navigation={
          <BottomNav
            current={current ?? sectionForPath(pathname)}
            destinations={{
              stock: "/items",
              register: apiMode ? "/items/new/photo" : "/items/new",
              recipes: mealsAvailable ? "/suggest" : undefined,
              disaster: mealsAvailable ? "/suggest/3days" : undefined,
            }}
          />
        }
      >
        {!apiMode && (
          <p className={styles.mockNotice}>
            <span className="rs-mock">お試しデータ</span>
          </p>
        )}
        <StockAuth allowIncompleteFamily={allowIncompleteFamily}>{children}</StockAuth>
      </AppFrame>
    </div>
  );
}
