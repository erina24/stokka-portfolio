"use client";

// UI-004 家族の条件(#32)
// - はじめてログインしたときは、ホームより先にこの画面(画面設計 UI-004)。あとから設定で直せる
// - 保存したら:はじめては、お試しの案内を1回出してから UI-018 おすすめの備蓄へ/2回目からは備蓄一覧へ
// - API:GET・PUT /v1/family(#99)・GET /v1/food-tags(#126)

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ApiError, apiFetch } from "@/lib/apiClient";
import { auth } from "@/lib/firebase";
import {
  COOKING_MINUTES,
  MAX_MEMBERS,
  emptyMember,
  toForm,
  toPutRequest,
  validate,
  type CookingMinutes,
  type FamilyForm,
  type FamilyResponse,
  type FoodTags,
} from "@/lib/family";
import {
  bindDrafts,
  clearDraft,
  invalidateMealDraft,
  readDraft,
  saveDraft,
} from "@/components/onboarding/drafts";
import { OnboardingProgress } from "@/components/onboarding/OnboardingProgress";
import {
  beginFirstRun,
  dismissFamilyGuide,
  familyProgress,
  finishFamilyStep,
  type Identity,
} from "@/components/onboarding/useOnboarding";
import type { Progress } from "@/components/onboarding/progress";
import { Button } from "@/components/shared-ui/primitives";
import ui from "@/components/shared-ui/shared-ui.module.css";
import { Icon } from "../items/Icon";
import { MemberCard } from "./MemberCard";
import { TrialNotice } from "./TrialNotice";
import styles from "./family.module.css";

type Load =
  | { status: "loading" }
  | { status: "error" }
  | { status: "ready"; firstTime: boolean; tags: FoodTags };

const SAVE_ERROR = "うまくいきませんでした。もう一度お試しください";

function mealConditions(form: FamilyForm) {
  const { cooking_time_minutes, members } = toPutRequest(form);
  return JSON.stringify([
    cooking_time_minutes,
    members.map(({ age_group, dislikes }) => [age_group, dislikes]),
  ]);
}

export default function FamilyPage() {
  const router = useRouter();
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [form, setForm] = useState<FamilyForm>({ cooking_time_minutes: null, members: [] });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [saveProblem, setSaveProblem] = useState<string | null>(null);
  const [trialNotice, setTrialNotice] = useState(false);
  const [guide, setGuide] = useState<{ identity: Identity; progress: Progress } | null>(null);
  const [freeText, setFreeText] = useState<Record<string, string>[]>([]);
  // 保存の二重送信を止める印。state は画面の更新を待つので、続けて押すとすり抜ける(#142 えなさん)
  const savingNow = useRef(false);
  const savedConditions = useRef("");

  // 家族の条件と、苦手な物の候補を一緒に読む
  useEffect(() => {
    let current = true;
    (async () => {
      await auth.authStateReady();
      const [family, tags] = await Promise.all([
        apiFetch<FamilyResponse>("/v1/family"),
        apiFetch<FoodTags>("/v1/food-tags"),
      ]);
      if (!current) return;
      let initialForm = toForm(family.body);
      savedConditions.current = mealConditions(initialForm);
      const firstTime = !family.body.family_setup_complete;
      const url = new URL(window.location.href);
      const user = auth.currentUser;
      if (user && (firstTime || url.searchParams.get("onboarding") === "1")) {
        try {
          const { body: me } = await apiFetch<{
            household_id: string;
            family_setup_complete: boolean;
          }>("/v1/me");
          if (!current || auth.currentUser?.uid !== user.uid) return;
          const identity = { uid: user.uid, household: me.household_id };
          bindDrafts(identity);
          const progress = firstTime
            ? beginFirstRun(identity, me.family_setup_complete)
            : familyProgress(identity);
          if (progress && progress.step !== 5) {
            const draft = readDraft<{ form: FamilyForm; freeText: Record<string, string>[] }>(
              identity,
              1,
            );
            if (draft) {
              initialForm = draft.form;
              setFreeText(draft.freeText);
            }
            setGuide({ identity, progress });
            if (firstTime && url.searchParams.get("onboarding") !== "1") {
              url.searchParams.set("onboarding", "1");
              window.history.replaceState(null, "", url);
            }
          }
        } catch {
          // The family form remains available if onboarding cannot verify the household.
        }
      }
      if (!current) return;
      setForm(initialForm);
      setLoad({
        status: "ready",
        firstTime: !family.body.family_setup_complete,
        tags: tags.body,
      });
    })().catch(() => current && setLoad({ status: "error" }));
    return () => {
      current = false;
    };
  }, [attempt]);

  useEffect(() => {
    if (guide && load.status === "ready" && !saving && !trialNotice) {
      saveDraft(guide.identity, 1, { form, freeText });
    }
  }, [guide, load, form, freeText, saving, trialNotice]);

  if (load.status === "loading") return <p className="rs-loading">読みこみ中…</p>;
  if (load.status === "error") {
    return (
      <div className="rs-message" role="alert">
        <p>うまくいきませんでした。もう一度お試しください</p>
        <button type="button" className="rs-btn" onClick={() => setAttempt((n) => n + 1)}>
          再読み込み
        </button>
      </div>
    );
  }

  const setMember = (i: number) => (member: FamilyForm["members"][number]) =>
    setForm((f) => ({ ...f, members: f.members.map((m, j) => (j === i ? member : m)) }));

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (savingNow.current || load.status !== "ready") return;
    const found = validate(form);
    setErrors(found);
    setSaveProblem(null);
    if (Object.keys(found).length > 0) return;
    savingNow.current = true;
    setSaving(true);
    try {
      const { body: savedFamily } = await apiFetch<FamilyResponse>("/v1/family", {
        method: "PUT",
        body: JSON.stringify(toPutRequest(form)),
      });
      // はじめての保存だけ、お試しの案内を出す。2回目から(設定から直したとき)は設定の画面へもどる
      // (要件定義 UI-004・#117 えなさん①)
      if (guide && savedFamily.family_setup_complete) {
        if (savedConditions.current !== mealConditions(form)) invalidateMealDraft(guide.identity);
        savedConditions.current = mealConditions(form);
        clearDraft(guide.identity, 1);
        setForm(toForm(savedFamily));
        setFreeText([]);
        const progress = finishFamilyStep(guide.identity, true);
        if (progress) setGuide({ ...guide, progress });
      }
      if (load.firstTime) setTrialNotice(true);
      else if (guide && savedFamily.family_setup_complete) router.push("/items/recommended");
      else router.push("/settings?saved=1");
    } catch (error) {
      setSaveProblem(
        error instanceof ApiError && error.status === 422 ? error.message : SAVE_ERROR,
      );
    } finally {
      savingNow.current = false;
      setSaving(false);
    }
  }

  return (
    <form className={`rs-form ${styles.page}`} onSubmit={save} noValidate>
      {/* 保存中・お試しの案内が出ているあいだは、入力欄やボタンを全部さわれなくする(#142 えなさん①②) */}
      <fieldset className={styles.lock} disabled={saving || trialNotice} inert={trialNotice}>
        {guide && (
          <OnboardingProgress
            step={1}
            progress={guide.progress}
            identity={guide.identity}
            onLeave={() => saveDraft(guide.identity, 1, { form, freeText })}
            onClose={
              saving || trialNotice
                ? undefined
                : () => {
                    if (dismissFamilyGuide(guide.identity)) setGuide(null);
                  }
            }
          />
        )}
        {/* はじめての登録のときは戻る先がないので、設定から開いたときだけ「戻る」を出す */}
        {!load.firstTime && !guide && (
          <Link href="/settings" className={`rs-back ${styles.back}`}>
            <Icon name="back" size={16} />
            戻る
          </Link>
        )}
        <h1 className={`rs-h1 ${styles.title}`}>
          <Icon name="users" size={22} />
          {guide ? "家族の情報を登録しよう" : "家族設定"}
        </h1>
        <p className="rs-lead">
          はじめに家族のことを教えてください。家族に合うごはんと備蓄の量がわかります。
        </p>

        {form.members.map((member, i) => (
          <MemberCard
            key={member.member_id ?? `new-${i}`}
            index={i}
            member={member}
            tags={load.tags}
            error={errors[`nickname-${i}`]}
            canRemove={form.members.length > 1}
            onChange={setMember(i)}
            draftText={freeText[i]}
            onDraftText={(key, text) =>
              setFreeText((current) =>
                Array.from({ length: form.members.length }, (_, j) =>
                  j === i ? { ...current[j], [key]: text } : (current[j] ?? {}),
                ),
              )
            }
            onRemove={() => {
              setForm((f) => ({ ...f, members: f.members.filter((_, j) => j !== i) }));
              setFreeText((current) => current.filter((_, j) => j !== i));
            }}
          />
        ))}
        {errors.members && <p className="rs-error">{errors.members}</p>}

        <div className="rs-action-stack">
          {form.members.length < MAX_MEMBERS && (
            <Button
              variant="secondary"
              onClick={() => setForm((f) => ({ ...f, members: [...f.members, emptyMember()] }))}
            >
              <Icon name="plus" size={18} />
              家族を追加
            </Button>
          )}

          <div className="rs-field">
            <label htmlFor="cooking">調理時間（家族全体で1つ）</label>
            <select
              id="cooking"
              className={ui.input}
              value={form.cooking_time_minutes ?? ""}
              aria-invalid={errors.cooking ? true : undefined}
              onChange={(e) =>
                setForm((f) => ({
                  ...f,
                  cooking_time_minutes: Number(e.target.value) as CookingMinutes,
                }))
              }
            >
              <option value="" disabled>
                選んでください
              </option>
              {COOKING_MINUTES.map((n) => (
                <option key={n} value={n}>
                  {n}分以内
                </option>
              ))}
            </select>
            {errors.cooking && <p className="rs-error">{errors.cooking}</p>}
          </div>

          {saveProblem && (
            <p className="rs-error" role="alert">
              {saveProblem}
            </p>
          )}
          <Button type="submit" disabled={saving}>
            {saving ? "保存中…" : guide ? "家族の情報を保存して次へ" : "家族設定を保存"}
          </Button>
          {guide && !load.firstTime && (
            <Button
              variant="secondary"
              disabled={saving}
              onClick={() => router.push("/items/recommended")}
            >
              保存済みの家族設定で次へ
            </Button>
          )}
        </div>

        <p className={`rs-hint ${styles.allergy}`}>
          アレルギーには対応していません。苦手なものに登録お願いします。
          <br />※ 商品の中の材料までは確認できません。原材料表示を必ず確かめてください。
        </p>
      </fieldset>

      {trialNotice && <TrialNotice onNext={() => router.push("/items/recommended")} />}
    </form>
  );
}
