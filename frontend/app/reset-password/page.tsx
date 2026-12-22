// UI-003 パスワード再設定画面
// - 登録のないメールアドレスでも、同じ文を出す(だれが登録しているかわからないようにするため)
// - 通信のエラーなどで送れなかったときは「送れませんでした」と出して、もう一度ためせるようにする(PR #57 えなさんの指摘②)
"use client";

import { FirebaseError } from "firebase/app";
import { sendPasswordResetEmail } from "firebase/auth";
import Link from "next/link";
import { useState } from "react";
import { resetSchema, toFieldErrors } from "../../lib/authSchemas";
import { auth } from "../../lib/firebase";
import { AuthScreen } from "../auth-ui/AuthScreen";
import styles from "../auth-ui/auth-screen.module.css";

export default function ResetPasswordPage() {
  const [email, setEmail] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sent, setSent] = useState(false);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    const parsed = resetSchema.safeParse({ email });
    if (!parsed.success) {
      setErrors(toFieldErrors(parsed.error));
      return;
    }
    setErrors({});
    setSent(false);
    setFailed(false);
    setLoading(true);
    try {
      await sendPasswordResetEmail(auth, parsed.data.email);
      setSent(true);
    } catch (err) {
      if (err instanceof FirebaseError && err.code === "auth/user-not-found") {
        // 登録がないときも「送りました」にする(上のコメントのとおり)
        setSent(true);
      } else {
        // 通信のエラーなど:送れていないので、もう一度ためしてもらう
        setFailed(true);
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthScreen
      backHref="/login"
      title="パスワードを再設定"
      description="登録したメールアドレスに、再設定用のメールを送ります。"
    >
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <div className={styles.field}>
          <label htmlFor="reset-email">メールアドレス</label>
          <input
            id="reset-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
            aria-invalid={errors.email ? true : undefined}
            aria-describedby={errors.email ? "reset-email-error" : undefined}
          />
          {errors.email && (
            <p id="reset-email-error" className={styles.error} role="alert">
              {errors.email}
            </p>
          )}
        </div>

        {failed && (
          <div className={styles.notice} role="alert">
            <p>送れませんでした。通信を確かめて、もう一度お試しください。</p>
          </div>
        )}
        {sent && (
          <p className={styles.success} role="status">
            メールを送りました。メールのリンクから新しいパスワードを決めてください。
          </p>
        )}

        <button type="submit" className={styles.button} disabled={loading}>
          {loading ? "読みこみ中…" : "再設定メールを送る"}
        </button>
      </form>
      <div className={styles.links}>
        <Link href="/login">ログインに戻る</Link>
      </div>
    </AuthScreen>
  );
}
