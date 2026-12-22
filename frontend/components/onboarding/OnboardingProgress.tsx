import Link from "next/link";
import { foodDraftHref, type Identity } from "./drafts";
import { canVisitStep, stepLabels, stepRoutes, type Progress, type Step } from "./progress";
import styles from "./onboarding.module.css";

export function OnboardingProgress({
  step,
  progress,
  onClose,
  identity,
  onLeave,
}: {
  step: Step;
  progress: Progress;
  onClose?: () => void;
  identity?: Identity | null;
  onLeave?: (event: { preventDefault(): void }) => void;
}) {
  return (
    <section className={styles.guide} aria-label="初回案内">
      {onClose && (
        <button type="button" className={styles.close} onClick={onClose}>
          案内を閉じる
        </button>
      )}
      <ol className={styles.steps} aria-label="初回案内のステップ">
        {stepLabels.map((label, index) => {
          const number = index + 1;
          const complete = number < progress.step;
          const current = number === step;
          const state = current
            ? "現在"
            : complete
              ? "完了"
              : number === progress.step
                ? "到達済み"
                : "未完了";
          const href =
            number === 1
              ? "/family?onboarding=1"
              : number === 3
                ? foodDraftHref(identity)
                : stepRoutes[index];
          const content = (
            <>
              <span className={styles.dot} aria-hidden="true">
                {complete && !current ? "✓" : number}
              </span>
              <span>{label}</span>
            </>
          );
          return (
            <li key={label} aria-current={current ? "step" : undefined} data-complete={complete}>
              {canVisitStep(number, step, progress.step, !onClose) ? (
                <Link href={href} onNavigate={onLeave} aria-label={state + "：" + label}>
                  {content}
                </Link>
              ) : (
                <span aria-label={state + "：" + label}>{content}</span>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
