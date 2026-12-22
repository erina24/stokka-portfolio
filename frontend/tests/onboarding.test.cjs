const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const ts = require("typescript");

function load() {
  const source = readFileSync(join(__dirname, "../components/onboarding/progress.ts"), "utf8");
  const exports = {};
  runInNewContext(
    ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText,
    { exports },
  );
  return exports;
}

test("progress is separate from family setup and rejects foreign and invalid snapshots", () => {
  const { readProgress, startProgress, advanceProgress } = load();
  const started = startProgress("home-a");
  const next = advanceProgress(started, 1, true);
  assert.equal(advanceProgress(started, 1, false), started);
  assert.equal(advanceProgress(started, 3, true), started);
  assert.equal(next.step, 2);
  assert.equal(readProgress(JSON.stringify(next), "home-b"), null);
  assert.equal(readProgress("{", "home-a"), null);
  assert.equal(readProgress(JSON.stringify({ ...next, step: 7 }), "home-a"), null);
});

test("returning to an earlier step cannot regress progress or forget registration outcomes", () => {
  const { startProgress, advanceProgress, readProgress } = load();
  const started = startProgress("home-a");
  const recommended = advanceProgress(started, 1, true);
  const registered = { ...recommended, templates: { 101: "saved", 102: "unknown" } };
  const food = advanceProgress(registered, 2, true);
  assert.equal(advanceProgress(food, 2, true), food);
  const restored = readProgress(JSON.stringify(food), "home-a");
  assert.equal(restored.templates["101"], "saved");
  assert.equal(restored.templates["102"], "unknown");
  const end = advanceProgress(advanceProgress(restored, 3, true), 4, true);
  assert.equal(end.step, 5);
});

test("the family guide is added to the current family UI while normal settings keep their title and return link", () => {
  const { createElement } = require("react");
  const { renderToStaticMarkup } = require("react-dom/server");
  const path = join(__dirname, "../app/family/page.tsx");
  const source = readFileSync(path, "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText;
  function render(firstTime) {
    let hook = 0;
    const values = [
      { status: "ready", firstTime, tags: {} },
      0,
      { members: [{ age_group: "adult", dislikes: [] }], cooking_time_minutes: 20 },
      {},
      false,
      null,
      false,
      firstTime ? { progress: { step: 1 } } : null,
      [],
    ];
    const exports = {};
    const Link = ({ children, href }) => createElement("a", { href }, children);
    const Button = ({ children, ...props }) => createElement("button", props, children);
    runInNewContext(compiled, {
      exports,
      require(id) {
        if (id === "react/jsx-runtime") return require(id);
        if (id === "react")
          return {
            useState: () => [values[hook++]],
            useEffect() {},
            useRef: () => ({}),
          };
        if (id === "next/link") return Link;
        if (id === "next/navigation") return { useRouter: () => ({}) };
        if (id === "@/lib/family") return { COOKING_MINUTES: [20], MAX_MEMBERS: 4 };
        return {
          Button,
          Icon: () => null,
          MemberCard: () => createElement("section", null, "家族カード"),
          OnboardingProgress: () => createElement("nav", { "aria-label": "初回案内" }),
        };
      },
    });
    return renderToStaticMarkup(createElement(exports.default));
  }
  const normal = render(false);
  assert.match(normal, /<h1[^>]*>家族設定<\/h1>/);
  assert.match(normal, /href="\/settings"/);
  assert.match(normal, /家族設定を保存/);
  assert.doesNotMatch(normal, /aria-label="初回案内"/);
  const guided = render(true);
  assert.match(guided, /<h1[^>]*>家族の情報を登録しよう<\/h1>/);
  assert.match(guided, /aria-label="初回案内"/);
  assert.match(guided, /家族カード/);
  assert.doesNotMatch(guided, /href="\/settings"/);
});

test("the progress bar permits revisiting reached steps only while navigation is safe", () => {
  const { canVisitStep } = load();
  assert.equal(canVisitStep(1, 3, 3, false), true);
  assert.equal(canVisitStep(2, 3, 3, false), true);
  assert.equal(canVisitStep(3, 1, 3, false), true);
  assert.equal(canVisitStep(3, 3, 3, false), false);
  assert.equal(canVisitStep(4, 3, 3, false), false);
  assert.equal(canVisitStep(1, 3, 3, true), false);
});

test("drafts keep file references in memory and clear on household changes, sign-out and completion", () => {
  const source = readFileSync(join(__dirname, "../components/onboarding/drafts.ts"), "utf8");
  let authChanged;
  const auth = {
    currentUser: { uid: "a" },
    onAuthStateChanged: (callback) => {
      authChanged = callback;
    },
  };
  const exports = {};
  runInNewContext(
    ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText,
    { exports, require: () => ({ auth }) },
  );
  const {
    bindDrafts,
    readDraft,
    saveDraft,
    clearDraft,
    readFoodDraft,
    saveFoodDraft,
    foodDraftHref,
    forgetFoodRoute,
    invalidateMealDraft,
  } = exports;
  const home = { uid: "a", household: "one" };
  const other = { uid: "a", household: "two" };
  const draft = { front: new File(["synthetic"], "sample.png"), confirmed: true };
  bindDrafts(home);
  saveDraft(home, 3, draft);
  assert.equal(readDraft(home, 3), draft);
  assert.equal(readDraft(other, 3), undefined);
  bindDrafts(other);
  bindDrafts(home);
  assert.equal(readDraft(home, 3), undefined);
  saveDraft(home, 3, draft);
  auth.currentUser = null;
  authChanged(null);
  auth.currentUser = { uid: "a" };
  bindDrafts(home);
  assert.equal(readDraft(home, 3), undefined);
  saveDraft(home, 3, draft);
  clearDraft(home, 3);
  assert.equal(readDraft(home, 3), undefined);
  saveDraft(home, 3, draft);
  saveFoodDraft(home, "/items/new/photo", draft);
  saveFoodDraft(home, "/items/new?template=123", { templateId: "123" });
  assert.equal(foodDraftHref(home), "/items/new?template=123");
  assert.equal(readFoodDraft(home, "/items/new/photo"), draft);
  forgetFoodRoute(home, "/items/new?template=123");
  assert.equal(readFoodDraft(home, "/items/new?template=123"), undefined);
  assert.equal(readFoodDraft(home, "/items/new/photo"), draft);
  saveDraft(home, 4, { result: { suggestions: [] } });
  invalidateMealDraft(home);
  assert.equal(readDraft(home, 4).invalidated, true);
  assert.equal(readDraft(home, 4).result, undefined);
  clearDraft(home);
  assert.equal(readDraft(home, 3), undefined);
});
