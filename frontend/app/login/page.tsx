// UI-001 ログイン画面
// - メール+パスワードを上に大きく、Google を下に置く(画面設計:家族で1つのアカウントを使うため)
// - まちがえたときは「メールアドレスかパスワードがちがいます」だけ出す(どちらがちがうかは出さない)
"use client";

import { GoogleAuthProvider, signInWithEmailAndPassword, signInWithPopup } from "firebase/auth";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { prepareAccount, SETUP_ERROR_MESSAGE } from "../../hooks/useAuth";
import { loginSchema, toFieldErrors } from "../../lib/authSchemas";
import { auth } from "../../lib/firebase";
import { AuthScreen } from "../auth-ui/AuthScreen";
import styles from "../auth-ui/auth-screen.module.css";
import { EyeIcon } from "../../components/EyeIcon";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);

  // ログインできたら、家庭の準備(GET /v1/me・なければ作る)が終わってから次の画面へ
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
    const parsed = loginSchema.safeParse({ email, password });
    if (!parsed.success) {
      setErrors(toFieldErrors(parsed.error));
      return;
    }
    setErrors({});
    setLoading(true);
    try {
      await signInWithEmailAndPassword(auth, parsed.data.email, parsed.data.password);
    } catch {
      setErrors({ form: "メールアドレスかパスワードがちがいます" });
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
      setErrors({ form: "Google でログインできませんでした。もう一度お試しください" });
      setLoading(false);
      return;
    }
    await goNext();
  }

  return (
    <AuthScreen backHref="/" title="ログイン" description="家族の備えを、ここから。">
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <div className={styles.field}>
          <label htmlFor="login-email">メールアドレス</label>
          <input
            id="login-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
            aria-invalid={errors.email ? true : undefined}
            aria-describedby={errors.email ? "login-email-error" : undefined}
          />
          {errors.email && (
            <p id="login-email-error" className={styles.error} role="alert">
              {errors.email}
            </p>
          )}
        </div>

        <div className={styles.field}>
          <label htmlFor="login-password">パスワード</label>
          <input
            id="login-password"
            type={showPassword ? "text" : "password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            aria-invalid={errors.password ? true : undefined}
            aria-describedby={errors.password ? "login-password-error" : undefined}
          />
          <button
            type="button"
            className={styles.toggle}
            onClick={() => setShowPassword((v) => !v)}
            aria-pressed={showPassword}
            aria-controls="login-password"
          >
            <EyeIcon />
            {showPassword ? "パスワードを隠す" : "パスワードを表示する"}
          </button>
          {errors.password && (
            <p id="login-password-error" className={styles.error} role="alert">
              {errors.password}
            </p>
          )}
        </div>

        {errors.form && (
          <div className={styles.notice} role="alert">
            <p>{errors.form}</p>
          </div>
        )}

        <button type="submit" className={styles.button} disabled={loading}>
          {loading ? "読みこみ中…" : "ログイン"}
        </button>
      </form>

      <div>
        <p className={styles.divider}>または</p>
        <button type="button" className={styles.button} onClick={onGoogle} disabled={loading}>
          Googleでログイン
        </button>
      </div>

      <div className={styles.links}>
        <Link href="/reset-password">パスワードを忘れた方</Link>
        <Link href="/signup">新規登録する</Link>
      </div>
    </AuthScreen>
  );
}
