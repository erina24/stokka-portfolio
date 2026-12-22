export type Step = 1 | 2 | 3 | 4;

export const stepRoutes = [
  "/family",
  "/items/recommended",
  "/items/new/photo",
  "/suggest",
] as const;
export const stepLabels = ["家族", "備えたい食品", "食品登録", "レシピ"] as const;

export type Progress = {
  version: 1;
  household: string;
  step: Step | 5;
  registered: boolean;
  templates: Record<string, "saved" | "unknown">;
  selected?: string[];
};

export function startProgress(household: string): Progress {
  return { version: 1, household, step: 1, registered: false, templates: {} };
}

export const progressKey = (uid: string) => `stokka:onboarding:v1:${uid}`;

export function readProgress(raw: string | null, household: string): Progress | null {
  try {
    const state = JSON.parse(raw ?? "null") as Progress | null;
    if (
      !state ||
      state.version !== 1 ||
      state.household !== household ||
      ![1, 2, 3, 4, 5].includes(state.step) ||
      typeof state.registered !== "boolean" ||
      !state.templates ||
      typeof state.templates !== "object" ||
      Array.isArray(state.templates) ||
      Object.entries(state.templates).some(
        ([id, result]) => !/^\d+$/.test(id) || (result !== "saved" && result !== "unknown"),
      ) ||
      (state.selected !== undefined &&
        (!Array.isArray(state.selected) || state.selected.some((id) => !/^\d+$/.test(id))))
    )
      return null;
    return state;
  } catch {
    return null;
  }
}

export function advanceProgress(state: Progress, step: Step, completed: boolean): Progress {
  return completed && step === state.step
    ? { ...state, step: (step + 1) as Progress["step"] }
    : state;
}

export function canVisitStep(
  number: number,
  current: Step,
  reached: Progress["step"],
  locked: boolean,
) {
  return !locked && reached !== 5 && number <= reached && number !== current;
}
