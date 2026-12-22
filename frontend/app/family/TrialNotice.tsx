"use client";

// はじめての保存のあとに1回だけ出す、お試しの案内(画面設計 UI-004・要件 FR-013)
// - 出たら、案内のボタンに入力の場所(フォーカス)を移す(#142 えなさん①)
// - 案内の中で押せるのはボタン1つだけなので、Tab を押してもボタンから動かないようにする
//   (うしろのヘッダーや下のタブへ移らないように・#142 えなさんの再確認)
// - うしろのフォームは、page.tsx の側でさわれなくしている
// - 写真の1日の回数は画面に書かず、今月の利用の API から出す(読みこめないときは数字なしの文・#103 ぱんさんの指摘)

import { useEffect, useRef, useState } from "react";
import { getUsage } from "@/lib/billing";
import { trialWelcomeNote, type Usage } from "@/lib/usage";
import styles from "./family.module.css";

export function TrialNotice({ onNext }: { onNext: () => void }) {
  const button = useRef<HTMLButtonElement>(null);
  const [usage, setUsage] = useState<Usage | null>(null);

  useEffect(() => {
    let current = true;
    getUsage()
      .then((value) => current && setUsage(value))
      .catch(() => undefined); // 読みこめなくても、数字なしの文で案内は出す
    return () => {
      current = false;
    };
  }, []);

  useEffect(() => {
    button.current?.focus();
  }, []);

  return (
    <div className="rs-dialog-back">
      <div
        className="rs-dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="trial-title"
        onKeyDown={(e) => {
          if (e.key !== "Tab") return;
          e.preventDefault();
          button.current?.focus();
        }}
      >
        <p id="trial-title">{trialWelcomeNote(usage)}</p>
        <div className={styles.trialAction}>
          <button type="button" className="rs-btn" ref={button} onClick={onNext}>
            おすすめの備蓄を見る
          </button>
        </div>
      </div>
    </div>
  );
}
