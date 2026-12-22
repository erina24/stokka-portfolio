"use client";

import { auth } from "@/lib/firebase";
import type { Step } from "./progress";

export type Identity = { uid: string; household: string };

let owner: Identity | undefined;
const drafts = new Map<Step, unknown>();
let observing = false;

function clear() {
  drafts.clear();
  owner = undefined;
}

function sameOwner(identity: Identity) {
  return owner?.uid === identity.uid && owner.household === identity.household;
}

// A verified household can use only its own drafts in this document.
export function bindDrafts(identity: Identity) {
  if (auth.currentUser?.uid !== identity.uid) return;
  if (!sameOwner(identity)) clear();
  owner = identity;
  if (!observing) {
    observing = true;
    if (typeof window !== "undefined") window.addEventListener("pagehide", clear);
    auth.onAuthStateChanged((user) => {
      if (owner && user?.uid !== owner.uid) clear();
    });
  }
}

function allowed(identity: Identity | null | undefined) {
  return identity && auth.currentUser?.uid === identity.uid && sameOwner(identity);
}

export function readDraft<T>(identity: Identity | null | undefined, step: Step) {
  return allowed(identity) ? (drafts.get(step) as T | undefined) : undefined;
}

export function saveDraft(identity: Identity | null | undefined, step: Step, draft: unknown) {
  if (allowed(identity)) drafts.set(step, draft);
}

export function clearDraft(identity: Identity | null | undefined, step?: Step) {
  if (!allowed(identity)) return;
  if (step) drafts.delete(step);
  else clear();
}

type RegistrationDrafts = { href: string; byRoute: Map<string, unknown> };

export function foodDraftHref(identity: Identity | null | undefined) {
  return readDraft<RegistrationDrafts>(identity, 3)?.href ?? "/items/new/photo";
}

export function readFoodDraft<T>(identity: Identity | null | undefined, href: string) {
  return readDraft<RegistrationDrafts>(identity, 3)?.byRoute.get(href) as T | undefined;
}

export function saveFoodDraft(identity: Identity | null | undefined, href: string, value: unknown) {
  if (!allowed(identity)) return;
  const byRoute = readDraft<RegistrationDrafts>(identity, 3)?.byRoute ?? new Map<string, unknown>();
  byRoute.set(href, value);
  saveDraft(identity, 3, { href, byRoute });
}

export function invalidateMealDraft(identity: Identity | null | undefined) {
  if (readDraft<{ result?: unknown }>(identity, 4)?.result) {
    saveDraft(identity, 4, { invalidated: true });
  }
}

export function forgetFoodRoute(identity: Identity | null | undefined, href: string) {
  readDraft<RegistrationDrafts>(identity, 3)?.byRoute.delete(href);
}
