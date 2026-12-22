"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/shared-ui/primitives";
import { Icon } from "../../Icon";
import styles from "./registration.module.css";

function ImagePlus() {
  return (
    <svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M16 5h6M19 2v6M21 11.5V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7.5m8.5 12-3.086-3.086a2 2 0 0 0-2.828 0L6 21" />
      <circle cx="9" cy="9" r="2" />
    </svg>
  );
}

export function PhotoPicker({
  side,
  disabled,
  file,
  onSelection,
  onRemove,
}: {
  side: "front" | "back";
  disabled: boolean;
  file?: File;
  onSelection: (file?: File) => void;
  onRemove: () => void;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<string>();
  const label = side === "front" ? "写真1" : "写真2";

  useEffect(() => {
    if (!file) {
      if (input.current) input.current.value = "";
      setPreview(undefined);
      return;
    }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  useEffect(() => {
    if (disabled && dialog.current?.open) dialog.current.close();
  }, [disabled]);

  function choose(camera: boolean) {
    const picker = input.current;
    if (disabled || !picker || !dialog.current?.open) return;
    if (camera) picker.setAttribute("capture", "environment");
    else picker.removeAttribute("capture");
    dialog.current?.close();
    picker.click();
  }

  function remove() {
    if (disabled || !input.current) return;
    input.current.value = "";
    onSelection();
    onRemove();
  }

  return (
    <div className={styles.slot}>
      <Button
        variant="secondary"
        className={styles.photoTile}
        aria-label={`${label}を${file ? "差し替える" : "追加する"}`}
        aria-haspopup="dialog"
        disabled={disabled}
        onClick={(event) => {
          event.currentTarget.focus({ preventScroll: true });
          dialog.current?.showModal();
        }}
      >
        {preview ? (
          // User-selected image displayed locally as a thumbnail.
          // eslint-disable-next-line @next/next/no-img-element
          <img src={preview} alt="" />
        ) : (
          <ImagePlus />
        )}
        <strong>
          {label}
          {side === "back" && "（任意）"}
        </strong>
        <span>{file ? "差し替える" : "追加する"}</span>
      </Button>
      <input
        ref={input}
        id={`${side}-image`}
        type="file"
        name={`${side}_image`}
        accept="image/*,.heic,.heif"
        aria-label={label}
        hidden
        onChange={(event) => {
          const selected = event.currentTarget.files?.[0];
          onSelection(selected);
        }}
      />
      {file && (
        <Button variant="secondary" disabled={disabled} onClick={remove}>
          {label}を削除
        </Button>
      )}
      <dialog ref={dialog} className={styles.sourceDialog} aria-labelledby={id}>
        <h2 id={id}>{label}を選ぶ</h2>
        <Button variant="secondary" onClick={() => choose(true)}>
          <Icon name="camera" size={23} />
          <strong>写真を撮る</strong>
          <Icon name="chevronRight" size={23} />
        </Button>
        <Button variant="secondary" onClick={() => choose(false)}>
          <ImagePlus />
          <strong>アルバムから選ぶ</strong>
          <Icon name="chevronRight" size={23} />
        </Button>
        <Button className={styles.closeSource} onClick={() => dialog.current?.close()}>
          閉じる
        </Button>
      </dialog>
    </div>
  );
}
