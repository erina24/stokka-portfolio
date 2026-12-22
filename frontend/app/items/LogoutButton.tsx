"use client";

import { signOut } from "firebase/auth";
import { useId, useRef, useState } from "react";
import { auth } from "@/lib/firebase";
import styles from "./logout.module.css";

export function LogoutButton({
  className = styles.trigger,
  children = "ログアウト",
}: { className?: string; children?: React.ReactNode } = {}) {
  const titleId = useId();
  const descriptionId = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const signingOut = useRef(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);

  function openConfirmation() {
    if (dialog.current?.open || signingOut.current) return;
    setFailed(false);
    trigger.current?.focus();
    dialog.current?.showModal();
    cancel.current?.focus();
  }

  async function confirmLogout() {
    if (signingOut.current) return;
    signingOut.current = true;
    setPending(true);
    setFailed(false);

    try {
      await signOut(auth);
    } catch {
      signingOut.current = false;
      setPending(false);
      setFailed(true);
      return;
    }

    // Discard the in-memory stock screen and route cache after Firebase clears the session.
    window.location.replace("/login");
  }

  return (
    <>
      <button type="button" className={className} ref={trigger} onClick={openConfirmation}>
        {children}
      </button>
      <dialog
        ref={dialog}
        className={styles.dialog}
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        onCancel={(event) => {
          if (signingOut.current) event.preventDefault();
        }}
      >
        <h1 id={titleId}>ログアウトしますか？</h1>
        <p id={descriptionId}>もう一度見るにはログインが必要です。登録したストックは残ります。</p>
        {failed && (
          <p className={styles.error} role="alert">
            ログアウトできませんでした。もう一度お試しください。
          </p>
        )}
        <div className={styles.actions}>
          <button
            type="button"
            className="rs-btn rs-btn-sub"
            ref={cancel}
            autoFocus
            disabled={pending}
            onClick={() => dialog.current?.close()}
          >
            キャンセル
          </button>
          <button type="button" className="rs-btn" disabled={pending} onClick={confirmLogout}>
            {pending ? "ログアウト中…" : "ログアウト"}
          </button>
        </div>
      </dialog>
    </>
  );
}
