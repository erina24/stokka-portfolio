import { useId } from "react";
import type { ComponentPropsWithoutRef, ReactNode } from "react";
import { categoryLabels } from "./categories";
import styles from "./shared-ui.module.css";

type ButtonProps = ComponentPropsWithoutRef<"button">;

export function Button({
  variant = "primary",
  type = "button",
  className,
  ...props
}: ButtonProps & { variant?: "primary" | "secondary" }) {
  return (
    <button
      type={type}
      className={[styles.button, styles[variant], className].filter(Boolean).join(" ")}
      {...props}
    />
  );
}

export function IconButton({
  label,
  type = "button",
  className,
  ...props
}: Omit<ButtonProps, "aria-label"> & { label: string }) {
  return (
    <button
      type={type}
      aria-label={label}
      className={[styles.iconButton, className].filter(Boolean).join(" ")}
      {...props}
    />
  );
}

type TextFieldProps = ComponentPropsWithoutRef<"input"> & {
  label: ReactNode;
  description?: string;
  error?: string;
};

export function TextField({
  id,
  label,
  description,
  error,
  "aria-describedby": describedBy,
  "aria-invalid": invalid,
  className,
  ...props
}: TextFieldProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const descriptionId = description ? inputId + "-description" : undefined;
  const errorId = error ? inputId + "-error" : undefined;

  return (
    <div className={styles.field}>
      <label htmlFor={inputId}>{label}</label>
      {description && (
        <div id={descriptionId} className={styles.hint}>
          {description}
        </div>
      )}
      <input
        {...props}
        id={inputId}
        className={[styles.input, className].filter(Boolean).join(" ")}
        aria-describedby={
          [describedBy, descriptionId, errorId].filter(Boolean).join(" ") || undefined
        }
        aria-invalid={error ? true : invalid}
      />
      {error && (
        <div id={errorId} className={styles.error}>
          {error}
        </div>
      )}
    </div>
  );
}

export function Card({ className, ...props }: ComponentPropsWithoutRef<"div">) {
  return <div className={[styles.card, className].filter(Boolean).join(" ")} {...props} />;
}

export function LoadingStatus({
  message,
  variant = "inline",
}: {
  message?: string;
  variant?: "inline" | "prominent";
}) {
  return (
    <div
      className={variant === "prominent" ? `${styles.status} ${styles.prominent}` : styles.status}
      role="status"
    >
      {message && (
        <>
          <span className={styles.spinner} aria-hidden="true" />
          {message}
        </>
      )}
    </div>
  );
}

export function CategoryIllustration({
  category,
  alt = "",
}: {
  category?: string | null;
  alt?: string;
}) {
  const code = category && Object.hasOwn(categoryLabels, category) ? category : "other";
  return (
    // These small, pre-sized SVGs are served as-is.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      className={styles.illustration}
      src={`/shared-ui/categories/${code}.svg`}
      width={64}
      height={56}
      alt={alt}
    />
  );
}
