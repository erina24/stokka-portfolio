// ログインの状態と、アプリ側の家庭の状態をまとめて持つフック
// 流れ(API設計 1-2):
//   1. Firebase にログインしているか見る
//   2. GET /v1/me で家庭の状態を取る
//   3. 404 ACCOUNT_NOT_INITIALIZED なら、POST /v1/me/bootstrap で家庭を作る(2回呼んでも家庭は増えない)
"use client";

import { onAuthStateChanged, type User } from "firebase/auth";
import { useEffect, useState } from "react";
import { ApiError, apiFetch } from "../lib/apiClient";
import { auth } from "../lib/firebase";

export type Me = { user_id: string; household_id: string; family_setup_complete: boolean };

type State =
  | { status: "loading" }
  | { status: "signedOut" }
  | { status: "ready"; user: User; me: Me }
  | { status: "error"; message: string };

export async function loadMe(): Promise<Me> {
  try {
    return (await apiFetch<Me>("/v1/me")).body;
  } catch (e) {
    if (e instanceof ApiError && e.code === "ACCOUNT_NOT_INITIALIZED") {
      // 初めてのログイン:家庭とユーザーを作る(201 でも 200 でも同じ形で返る)
      return (await apiFetch<Me>("/v1/me/bootstrap", { method: "POST" })).body;
    }
    throw e;
  }
}

// 家族の条件の画面(/family・UI-004)ができたので true にした(Issue #32)
// false にすると、家族の条件がまだでも /home(ホーム)へ進める(画面がなかったときの形)
const FAMILY_SCREEN_READY: boolean = true;

// ログイン・新規登録のすぐあとに呼ぶ(PR #57 えなさんの指摘①)
// 家庭の状態をたしかめて(まだなら作って)から、次に行く画面を返す
// 家族の条件がまだなら /family(UI-004)、すんでいれば /items(ストック一覧)
// ホームの画面は画面設計 v0.7 でなくなったので、ストック一覧に行く(12/16 ゆりさんの修正依頼)
export async function prepareAccount(): Promise<string> {
  const me = await loadMe();
  if (!FAMILY_SCREEN_READY) return "/items";
  return me.family_setup_complete ? "/items" : "/family";
}

export const SETUP_ERROR_MESSAGE =
  "ログインはできましたが、準備がうまくいきませんでした。もう一度お試しください";

export function useAuth(): State {
  const [state, setState] = useState<State>({ status: "loading" });

  useEffect(() => {
    let generation = 0;
    const unsubscribe = onAuthStateChanged(auth, async (user) => {
      const request = ++generation;
      if (!user) {
        setState({ status: "signedOut" });
        return;
      }
      setState({ status: "loading" });
      try {
        const me = await loadMe();
        if (request === generation && auth.currentUser === user) {
          setState({ status: "ready", user, me });
        }
      } catch (e) {
        if (request !== generation || auth.currentUser !== user) return;
        setState({
          status: "error",
          message:
            e instanceof Error ? e.message : "うまくいきませんでした。もう一度お試しください",
        });
      }
    });
    return () => {
      generation++;
      unsubscribe();
    };
  }, []);

  return state;
}
