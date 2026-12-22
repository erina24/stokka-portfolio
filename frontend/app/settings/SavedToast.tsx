"use client";

// 家族の条件を設定から直して保存し、設定の画面にもどったとき(/settings?saved=1)に「保存しました」を数秒出す
// (備蓄一覧と同じ出し方・stock.css の rs-toast。要件定義 UI-004「設定から直したとき:設定へ戻る」)
import { useEffect, useState } from "react";

export function SavedToast() {
  const [show, setShow] = useState(false);

  // ① URL の ?saved=1 を見て出す(見たら URL から消す)
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("saved") !== "1") return;
    setShow(true);
    window.history.replaceState(null, "", "/settings");
  }, []);

  // ② 出ているあいだは、3秒で消すタイマーを動かす
  // (①と分けておくと、開発用の動かし方で処理が2回動いても、タイマーが消えずに残らない・#166 えなさんの確認)
  useEffect(() => {
    if (!show) return;
    const timer = setTimeout(() => setShow(false), 3000);
    return () => clearTimeout(timer);
  }, [show]);

  return show ? (
    <div className="rs-toast" role="status">
      保存しました
    </div>
  ) : null;
}
