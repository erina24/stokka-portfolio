"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiError, apiFetch } from "@/lib/apiClient";
import { auth } from "@/lib/firebase";
import {
  advanceProgress,
  progressKey,
  readProgress,
  startProgress,
  stepRoutes,
  type Progress,
  type Step,
} from "./progress";

import { bindDrafts, clearDraft, invalidateMealDraft, type Identity } from "./drafts";
export type { Identity } from "./drafts";
type FamilyStatus = { household_id: string; family_setup_complete: boolean };

function write(identity: Identity, progress: Progress) {
  if (auth.currentUser?.uid !== identity.uid) return false;
  try {
    sessionStorage.setItem(progressKey(identity.uid), JSON.stringify(progress));
    if (progress.step === 5) clearDraft(identity);
    return true;
  } catch {
    return false;
  }
}

export function familyProgress(identity: Identity) {
  if (auth.currentUser?.uid !== identity.uid) return null;
  try {
    return readProgress(sessionStorage.getItem(progressKey(identity.uid)), identity.household);
  } catch {
    return null;
  }
}

export function beginFirstRun(identity: Identity, familySetupComplete: boolean): Progress | null {
  if (familySetupComplete) return null;
  const previous = familyProgress(identity);
  if (previous) return previous.step === 1 ? previous : null;
  const progress = startProgress(identity.household);
  return write(identity, progress) ? progress : null;
}

export function finishFamilyStep(identity: Identity, familySetupComplete: boolean) {
  const previous = familyProgress(identity);
  if (!previous || previous.step === 5 || !familySetupComplete) return null;
  const progress = advanceProgress(previous, 1, true);
  return write(identity, progress) ? progress : null;
}

export function dismissFamilyGuide(identity: Identity) {
  const previous = familyProgress(identity);
  return previous ? write(identity, { ...previous, step: 5 }) : false;
}

export function useOnboarding(step: Step, enabled: boolean) {
  const [session, setSession] = useState<{ identity: Identity; progress: Progress } | null>(null);
  const [checking, setChecking] = useState(enabled);
  const [unverified, setUnverified] = useState(false);
  const router = useRouter();

  useEffect(() => {
    if (!enabled) return;
    let revision = 0;
    const unsubscribe = auth.onAuthStateChanged(async (user) => {
      const request = ++revision;
      setSession(null);
      setUnverified(false);
      if (!user) {
        setChecking(false);
        return;
      }
      let hasMarker = false;
      try {
        const raw = sessionStorage.getItem(progressKey(user.uid));
        if (!raw) return;
        hasMarker = true;
        const { body } = await apiFetch<FamilyStatus>("/v1/me");
        if (request !== revision || auth.currentUser?.uid !== user.uid) return;
        const identity = { uid: user.uid, household: body.household_id };
        bindDrafts(identity);
        let progress = readProgress(raw, identity.household);
        if (
          !progress ||
          (progress.step === 5 && step !== 2) ||
          (!body.family_setup_complete && step !== 1)
        )
          return;
        if (progress.step === 1 && body.family_setup_complete && step === 2) {
          progress = advanceProgress(progress, 1, true);
          if (!write(identity, progress)) return;
        }
        if (progress.step >= step) setSession({ identity, progress });
      } catch {
        if (request === revision) setUnverified(hasMarker);
      } finally {
        if (request === revision) setChecking(false);
      }
    });
    return () => {
      revision++;
      unsubscribe();
    };
  }, [enabled, step]);

  const active =
    enabled &&
    session &&
    auth.currentUser?.uid === session.identity.uid &&
    session.progress.step !== 5
      ? session
      : null;

  function update(change: (previous: Progress) => Progress) {
    if (!active) return false;
    try {
      const current = readProgress(
        sessionStorage.getItem(progressKey(active.identity.uid)),
        active.identity.household,
      );
      if (!current || current.step === 5) return false;
      const progress = change(current);
      if (!write(active.identity, progress)) return false;
      setSession({ identity: active.identity, progress });
      return true;
    } catch {
      return false;
    }
  }

  function next() {
    if (!update((state) => advanceProgress(state, step, true))) return false;
    router.push(step === 4 ? "/items" : stepRoutes[step]);
    return true;
  }

  // The journal is written before a POST. An interrupted request is treated as unknown.
  async function registerTemplate<T>(id: string, register: () => Promise<T>): Promise<T> {
    if (!active) return register();
    let accepted = false;
    const recorded = update((state) => {
      if (state.templates[id]) return state;
      accepted = true;
      return { ...state, templates: { ...state.templates, [id]: "unknown" } };
    });
    if (!recorded || !accepted) throw new Error("Unable to record template registration");
    try {
      const result = await register();
      invalidateMealDraft(active.identity);
      update((state) => ({ ...state, templates: { ...state.templates, [id]: "saved" } }));
      return result;
    } catch (error) {
      if (error instanceof ApiError && (error.status === 401 || error.status === 422)) {
        update((state) => {
          const templates = { ...state.templates };
          delete templates[id];
          return { ...state, templates };
        });
      } else invalidateMealDraft(active.identity);
      throw error;
    }
  }

  return {
    progress: active?.progress ?? null,
    identity: active?.identity ?? null,
    journal:
      enabled && session && auth.currentUser?.uid === session.identity.uid
        ? session.progress.templates
        : {},
    checking: enabled && checking,
    unverified: enabled && unverified,
    dismiss: () => update((state) => ({ ...state, step: 5 })),
    finishWithoutFood: () => {
      if (step === 3 && update((state) => ({ ...state, step: 5 }))) router.push("/items");
    },
    recordFood: () => {
      if (active) invalidateMealDraft(active.identity);
      return update((state) => ({ ...state, registered: true }));
    },
    selectTemplates: (selected: Set<string>) =>
      update((state) => ({ ...state, selected: [...selected] })),
    registerTemplate,
    next,
  };
}
