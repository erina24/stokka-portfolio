"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import { ExistingScreenFrame } from "../ExistingScreenFrame";

export function ItemsFrame({ children, legacy }: { children: ReactNode; legacy: ReactNode }) {
  const pathname = usePathname();
  if (
    pathname === "/items" ||
    pathname === "/items/new" ||
    pathname === "/items/new/photo" ||
    pathname === "/items/templates" ||
    /^\/items\/[0-9]+$/.test(pathname)
  ) {
    return <ExistingScreenFrame>{children}</ExistingScreenFrame>;
  }
  return legacy;
}
