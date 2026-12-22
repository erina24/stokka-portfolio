// Firebase の初期化(画面側)
// - ぱんさんの login-check(11/10)の firebase.ts をもとにしています
// - NEXT_PUBLIC_USE_AUTH_EMULATOR=1 のときは、練習用の環境(エミュレーター・ポート9099)につなぐ
// - ここに入る値(apiKey など)は公開されても大丈夫な種類。でも .env.local は Git に入れない
import { getApps, initializeApp } from "firebase/app";
import { connectAuthEmulator, getAuth } from "firebase/auth";

const app =
  getApps()[0] ??
  initializeApp({
    apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY || "demo-key",
    authDomain: process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN,
    projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID || "demo-rolling-stock",
  });

export const auth = getAuth(app);

// エミュレーターに2回つながないように、印をつけておく
const emulatorHost = process.env.NEXT_PUBLIC_AUTH_EMULATOR_URL || "http://127.0.0.1:9099";
if (
  process.env.NEXT_PUBLIC_USE_AUTH_EMULATOR === "1" &&
  !(auth as unknown as { _emulatorConfigured?: boolean })._emulatorConfigured
) {
  connectAuthEmulator(auth, emulatorHost, { disableWarnings: true });
  (auth as unknown as { _emulatorConfigured?: boolean })._emulatorConfigured = true;
}
