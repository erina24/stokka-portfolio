// ログイン・新規登録・パスワード再設定の入力チェック(Zod)
// - 前回の評価シートで「画面のフォームに Zod がない」が △ だったので入れる
// - 決まり(画面設計 UI-001〜003):メールの形/パスワードは6文字以上(8文字にするかは【決めること】)
import { z } from "zod";

const email = z
  .string()
  .trim()
  .min(1, "メールアドレスを入れてください")
  .email("メールアドレスの形で入れてください");
const password = z.string().min(6, "パスワードは6文字以上で入れてください");

export const loginSchema = z.object({ email, password });

export const signupSchema = z
  .object({ email, password, passwordConfirm: z.string() })
  .refine((v) => v.password === v.passwordConfirm, {
    message: "上のパスワードと同じものを入れてください",
    path: ["passwordConfirm"],
  });

export const resetSchema = z.object({ email });

// エラーを「項目名 → 文」の形にする(画面で項目のすぐ下に出すため)
export function toFieldErrors(error: z.ZodError): Record<string, string> {
  const out: Record<string, string> = {};
  for (const issue of error.issues) {
    const key = String(issue.path[0] ?? "form");
    out[key] ??= issue.message;
  }
  return out;
}
