"use client";

// のこり回数のお知らせを1行出す(#41)
// - 回数は GET /v1/billing/usage から読む(画面に上限の数字は書かない)
// - refreshKey が変わったら読み直す(写真を読み取ったあと・提案を探したあと)
// - 読みこめないとき・出さないときは何も出さない
// - 見た目は usage.module.css(淡い黄色のラベル)。className は位置の調整だけに使う
import { useEffect, useState } from "react";
import { getUsage } from "@/lib/billing";
import { usageNotice, type Usage } from "@/lib/usage";
import styles from "./usage.module.css";

export function UsageNotice({
  kind,
  refreshKey,
  className,
}: {
  kind: "photo" | "recipe";
  refreshKey?: unknown;
  className?: string;
}) {
  const [usage, setUsage] = useState<Usage | null>(null);

  useEffect(() => {
    let current = true;
    getUsage()
      .then((value) => current && setUsage(value))
      .catch(() => current && setUsage(null));
    return () => {
      current = false;
    };
  }, [refreshKey]);

  const text = usageNotice(usage, kind);
  return text === null ? null : (
    <p className={className ? `${styles.notice} ${className}` : styles.notice}>{text}</p>
  );
}
