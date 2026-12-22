// UI-002 新規登録画面
// - 家族みんなで、この1つのアカウントを使う
// - 登録できたら、家庭を作って(prepareAccount)から次の画面へ。家族の条件の画面(UI-004)ができるまでは在庫の画面へ(#74)
"use client";

import { createUserWithEmailAndPassword, GoogleAuthProvider, signInWithPopup } from "firebase/auth";
import { FirebaseError } from "firebase/app";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { prepareAccount, SETUP_ERROR_MESSAGE } from "../../hooks/useAuth";
import { signupSchema, toFieldErrors } from "../../lib/authSchemas";
import { auth } from "../../lib/firebase";
import { AuthScreen } from "../auth-ui/AuthScreen";
import styles from "../auth-ui/auth-screen.module.css";
import { EyeIcon } from "../../components/EyeIcon";

export default function SignupPage() {
  const router = useRouter();
  const [form, setForm] = useState({ email: "", password: "", passwordConfirm: "" });
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);

  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  // 登録できたら、家庭の準備が終わってから次の画面へ
  async function goNext() {
    try {
      router.push(await prepareAccount());
    } catch {
      setErrors({ form: SETUP_ERROR_MESSAGE });
    } finally {
      setLoading(false);
    }
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    const parsed = signupSchema.safeParse(form);
    if (!parsed.success) {
      setErrors(toFieldErrors(parsed.error));
      return;
    }
    setErrors({});
    setLoading(true);
    try {
      await createUserWithEmailAndPassword(auth, parsed.data.email, parsed.data.password);
    } catch (err) {
      if (err instanceof FirebaseError && err.code === "auth/email-already-in-use") {
        setErrors({ email: "このメールアドレスは登録済みです" });
      } else {
        setErrors({ form: "登録できませんでした。もう一度お試しください" });
      }
      setLoading(false);
      return;
    }
    await goNext();
  }

  async function onGoogle() {
    setLoading(true);
    try {
      await signInWithPopup(auth, new GoogleAuthProvider());
    } catch {
      setErrors({ form: "Google で登録できませんでした。もう一度お試しください" });
      setLoading(false);
      return;
    }
    await goNext();
  }

  return (
    <AuthScreen backHref="/" title="新規登録" description="家族の備えを、ここから。">
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <div className={styles.field}>
          <label htmlFor="signup-email">メールアドレス</label>
          <input
            id="signup-email"
            type="email"
            value={form.email}
            onChange={set("email")}
            autoComplete="email"
            aria-invalid={errors.email ? true : undefined}
            aria-describedby={errors.email ? "signup-email-error" : undefined}
          />
          {errors.email && (
            <p id="signup-email-error" className={styles.error} role="alert">
              {errors.email}
            </p>
          )}
        </div>

        <div className={styles.field}>
          <label htmlFor="signup-password">パスワード（6文字以上）</label>
          <input
            id="signup-password"
            type={showPassword ? "text" : "password"}
            value={form.password}
            onChange={set("password")}
            autoComplete="new-password"
            aria-invalid={errors.password ? true : undefined}
            aria-describedby={errors.password ? "signup-password-error" : undefined}
          />
          <button
            type="button"
            className={styles.toggle}
            onClick={() => setShowPassword((v) => !v)}
            aria-pressed={showPassword}
            aria-controls="signup-password"
          >
            <EyeIcon />
            {showPassword ? "パスワードを隠す" : "パスワードを表示する"}
          </button>
          {errors.password && (
            <p id="signup-password-error" className={styles.error} role="alert">
              {errors.password}
            </p>
          )}
        </div>

        <div className={styles.field}>
          <label htmlFor="signup-password-confirm">パスワード（確認）</label>
          <input
            id="signup-password-confirm"
            type={showConfirm ? "text" : "password"}
            value={form.passwordConfirm}
            onChange={set("passwordConfirm")}
            autoComplete="new-password"
            aria-invalid={errors.passwordConfirm ? true : undefined}
            aria-describedby={errors.passwordConfirm ? "signup-password-confirm-error" : undefined}
          />
          <button
            type="button"
            className={styles.toggle}
            onClick={() => setShowConfirm((v) => !v)}
            aria-pressed={showConfirm}
            aria-controls="signup-password-confirm"
          >
            <EyeIcon />
            {showConfirm ? "パスワードを隠す" : "パスワードを表示する"}
          </button>
          {errors.passwordConfirm && (
            <p id="signup-password-confirm-error" className={styles.error} role="alert">
              {errors.passwordConfirm}
            </p>
          )}
        </div>

        {errors.form && (
          <div className={styles.notice} role="alert">
            <p>{errors.form}</p>
          </div>
        )}

        <button type="submit" className={styles.button} disabled={loading}>
          {loading ? "読みこみ中…" : "登録する"}
        </button>
      </form>

      <div>
        <p className={styles.divider}>または</p>
        <button type="button" className={styles.button} onClick={onGoogle} disabled={loading}>
          Googleで登録
        </button>
      </div>

      <div className={styles.links}>
        <Link href="/login">ログインに戻る</Link>
      </div>
    </AuthScreen>
  );
}
