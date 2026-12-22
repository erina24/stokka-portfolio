"use client";

import { useId, useRef } from "react";
import type { ReactNode } from "react";
import { Button } from "./primitives";
import styles from "./shared-ui.module.css";

type ConfirmDialogProps = {
  title: string;
  description?: string;
  children?: ReactNode;
  triggerLabel: string;
  confirmLabel: string;
  cancelLabel?: string;
  onConfirm: () => void;
};

export function ConfirmDialog({
  title,
  description,
  children,
  triggerLabel,
  confirmLabel,
  cancelLabel = "キャンセル",
  onConfirm,
}: ConfirmDialogProps) {
  const id = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  function openDialog() {
    const element = dialog.current;
    if (!element || element.open) return;
    element.returnValue = "";
    element.showModal();
    if (element.scrollHeight > element.clientHeight) {
      heading.current?.focus({ preventScroll: true });
      element.scrollTop = 0;
    } else {
      cancel.current?.focus({ preventScroll: true });
    }
  }

  return (
    <>
      <Button variant="secondary" aria-haspopup="dialog" onClick={openDialog}>
        {triggerLabel}
      </Button>
      <dialog
        ref={dialog}
        className={styles.dialog}
        aria-labelledby={id + "-title"}
        aria-describedby={description ? id + "-description" : undefined}
        onClose={(event) => {
          if (event.currentTarget.returnValue === "confirm") onConfirm();
        }}
      >
        <h2 id={id + "-title"} ref={heading} tabIndex={-1}>
          {title}
        </h2>
        {description && <p id={id + "-description"}>{description}</p>}
        {children}
        <form method="dialog" className={styles.dialogActions}>
          <button
            ref={cancel}
            type="submit"
            value="cancel"
            className={`${styles.button} ${styles.secondary}`}
          >
            {cancelLabel}
          </button>
          <Button type="submit" value="confirm">
            {confirmLabel}
          </Button>
        </form>
      </dialog>
    </>
  );
}
