const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");
const ts = require("typescript");

class ApiError extends Error {
  constructor(status, code) {
    super("private upstream message");
    this.status = status;
    this.code = code;
  }
}

function loadModule(file, imports) {
  const source = readFileSync(join(__dirname, "..", file), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  });
  const exports = {};
  runInNewContext(outputText, { exports, require: (name) => imports[name], process: { env: {} } });
  return exports;
}

const today = loadModule("lib/today-meal.ts", {
  "./stock/options": loadModule("lib/stock/options.ts", {}),
});
function loadClient(apiFetch) {
  return loadModule("lib/today-meal-api.ts", {
    "./apiClient": { ApiError, apiFetch },
    "./today-meal": today,
  });
}

test("generation sends only max_results via the authenticated client", async () => {
  const body = { status: "not_found", suggestions: [], water: { stock_available_ml: null } };
  const { generateTodayMeal } = loadClient(async (path, init) => {
    assert.equal(path, "/v1/meal-suggestions");
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body), { max_results: 3 });
    return { body };
  });
  assert.equal(await generateTodayMeal(), body);
});

test("maps the public HTTP errors without using the upstream message", () => {
  const { todayMealApiError } = loadClient(() => {});
  for (const [status, code, expected = code] of [
    [401, "UNAUTHORIZED"],
    [503, "AUTH_SERVICE_UNAVAILABLE"],
    [404, "ACCOUNT_NOT_INITIALIZED"],
    [409, "FAMILY_NOT_CONFIGURED"],
    [409, "RECIPE_RESERVATION_EXPIRED"],
    [409, "STOCK_CONFLICT"],
    [429, "RECIPE_LIMIT_EXCEEDED"],
    [429, "RECIPE_SLOT_BUSY"],
    [502, "AI_OUTPUT_INVALID"],
    [503, "AI_SERVICE_UNAVAILABLE"],
    [504, "AI_SERVICE_UNAVAILABLE", "timeout"],
  ])
    assert.equal(todayMealApiError(new ApiError(status, code)), expected);
  assert.equal(todayMealApiError(new ApiError(500, "UNKNOWN")), "unknown");
  assert.equal(todayMealApiError(new Error("private error")), "network");
});

const mainCounts = { adult: 1, elementary: 1, preschool: 0 };
const zero = { adult: 0, elementary: 0, preschool: 0 };
const sample = {
  status: "success",
  member_count: 4,
  water: {},
  suggestions: [
    {
      recipe_id: "901",
      suggestion_id: "601",
      recipe_name: "さばご飯",
      cooking_minutes: 20,
      servings: 1.8,
      age_group_counts: mainCounts,
      nutrition_groups: [],
      stock_uses: [
        {
          stock_id: "101",
          stock_name: "残量確認が必要な食品",
          quantity: 1,
          unit_code: "can",
          calculation_status: "unknown",
        },
      ],
      additional_ingredients: [],
      alternatives: [
        {
          recipe_id: "902",
          recipe_name: "豆ご飯",
          servings: 0.8,
          age_group_counts: { ...zero, preschool: 1 },
        },
        {
          recipe_id: "903",
          recipe_name: "コーンご飯",
          servings: 1,
          age_group_counts: { ...zero, adult: 1 },
        },
        { recipe_id: "904", recipe_name: "野菜ご飯", servings: 1, age_group_counts: zero },
      ],
    },
    {
      recipe_id: "905",
      suggestion_id: "602",
      recipe_name: "ツナご飯",
      cooking_minutes: 10,
      servings: 1.8,
      age_group_counts: zero,
      nutrition_groups: [],
      stock_uses: [],
      additional_ingredients: [],
      alternatives: [],
    },
  ],
};

test("invalid counts on any main or alternative reject generation", async () => {
  for (const invalid of [
    undefined,
    null,
    {},
    { ...zero, adult: -1 },
    { ...zero, adult: 0.5 },
    { ...zero, adult: "1" },
  ]) {
    for (const variant of ["main", "alternative"]) {
      const body = JSON.parse(JSON.stringify(sample));
      const main = body.suggestions[1];
      if (variant === "main") main.age_group_counts = invalid;
      else
        main.alternatives = [
          { ...sample.suggestions[0].alternatives[0], age_group_counts: invalid },
        ];
      const api = loadClient(async () => ({ body }));
      await assert.rejects(
        api.generateTodayMeal(),
        (error) => api.todayMealApiError(error) === "AI_OUTPUT_INVALID",
      );
    }
  }
});

test("each dish renders its own counts and generation failures retain the selected candidate", async () => {
  const { createElement } = require("react");
  const { renderToStaticMarkup } = require("react-dom/server");
  let calls = 0;
  const api = loadClient(async () => {
    calls++;
    return {
      body: { ...sample, suggestions: [{ ...sample.suggestions[0], age_group_counts: null }] },
    };
  });
  const values = [sample, null, false, 0, 0, 1];
  const popup = {
    open: false,
    showModal() {
      assert.equal(this.open, false);
      this.open = true;
    },
    close() {
      this.open = false;
    },
    querySelector: () => null,
    focus() {},
  };
  const handlers = new Map();
  function render(progress = null) {
    let hook = 0;
    const { TodayMealPreview } = loadModule("app/suggest/TodayMealPreview.tsx", {
      "../items/Icon": { Icon: () => null },
      "@/components/onboarding/onboarding.module.css": { default: {} },
      "@/components/onboarding/drafts": { readDraft: () => undefined, saveDraft: () => {} },
      "@/components/onboarding/useOnboarding": { useOnboarding: () => ({ progress }) },
      "@/components/onboarding/OnboardingProgress": { OnboardingProgress: () => null },
      "@/components/shared-ui/primitives": { Button: "button", LoadingStatus: () => null },
      "@/components/shared-ui/shared-ui.module.css": {},
      "next/link": ({ href, children }) => createElement("a", { href }, children),
      "react/jsx-runtime": require("react/jsx-runtime"),
      react: {
        useState() {
          const slot = hook++;
          return [
            values[slot],
            (next) => {
              values[slot] = typeof next === "function" ? next(values[slot]) : next;
            },
          ];
        },
        useRef: (current) => ({ current: current === null ? popup : current }),
        useId: () => "candidate-dialog",
        useEffect: () => {},
      },
      "@/lib/today-meal": today,
      "@/lib/today-meal-api": api,
      "@/lib/today-meal.mock": {},
      "./today.module.css": {},
    });
    const element = TodayMealPreview({ apiMode: true });
    function visit(node) {
      if (Array.isArray(node)) return node.forEach(visit);
      if (node?.type === "button") {
        const label = [node.props.children].flat().find((child) => typeof child === "string");
        handlers.set(label?.trim(), node.props.onClick);
      }
      if (node?.props) visit(node.props.children);
    }
    visit(element);
    return renderToStaticMarkup(element);
  }
  const first = render();
  const guided = render({ step: 4 });
  assert.match(guided, /<span>登録した食品で<\/span><wbr\/><span>レシピを探そう<\/span>/);
  assert.match(guided, /食品登録へ戻る/);
  assert.match(guided, /案内を終えてストック一覧へ/);
  assert.match(guided, /COOK FROM YOUR STOCK/);
  assert.match(guided, /別の候補を見る/);
  assert.equal(calls, 0);
  assert.match(first, /COOK FROM YOUR STOCK/);
  assert.match(first, /M12 6v6l4 2/);
  assert.match(first, /M21 3v5h-5/);
  assert.match(first, /<h1[^>]*>今日のごはん<\/h1>/);
  assert.doesNotMatch(first, /href="\/suggest\/3days"/);
  for (const label of ["選んだ理由・栄養の目安", "苦手な人向けの代替料理", "水の備え"]) {
    assert.ok(first.includes(`<summary>${label}</summary>`), label);
  }

  assert.match(first, /（残りの量・使う量を確認してください）/);
  assert.match(first, /<h3>使うストック<\/h3>/);

  assert.match(first, /20分<\/p><h2>さばご飯<\/h2><p>大人1人・小学生1人<\/p>/);
  assert.match(first, /豆ご飯（未就学児（3歳以上）1人）/);
  assert.match(first, /コーンご飯（大人1人）/);
  assert.match(first, /<p>野菜ご飯<\/p>/);
  assert.doesNotMatch(first, /1\.8人分|0人/);
  assert.match(first, /href="\/recipes\/901\?suggestion_id=601"/);
  assert.match(first, /href="\/recipes\/902"/);
  const trigger = { currentTarget: { focus() {} } };
  handlers.get("別の候補を見る")(trigger);
  assert.equal(popup.open, true);
  const open = render();
  assert.match(open, /<article>.*さばご飯.*<\/article>/);
  assert.match(open, /<dialog[^>]*>.*ツナご飯（10分）.*href="\/recipes\/905\?suggestion_id=602"/);
  handlers.get("閉じる")();
  assert.equal(popup.open, false);
  assert.equal(values[4], 0);
  assert.equal(calls, 0);
  values[4] = 1;
  await handlers.get("もう一度レシピを探す")();
  assert.equal(values[4], 1);
  assert.match(render(), /<article>.*ツナご飯.*<\/article>/);
  assert.equal(values[0], sample);
  assert.equal(values[1], "AI_OUTPUT_INVALID");
  assert.equal(calls, 1);

  values[0] = {
    status: "not_found",
    member_count: 2,
    suggestions: [],
    water: {
      reference_period_days: 3,
      reference_required_ml: 18000,
      stock_known_ml: 6000,
      stock_available_ml: null,
      shortage_ml: null,
      calculation_status: "partial",
      message: "在庫の水の内容量を確認してください。",
    },
  };
  values[1] = null;
  const guidedNotFound = render({ step: 4 });
  assert.match(guidedNotFound, /食品登録へ戻る/);
  assert.match(guidedNotFound, /案内を終えてストック一覧へ/);
  assert.match(guidedNotFound, /確認できた分 6 L・容量不明あり/);
  assert.doesNotMatch(guidedNotFound, /COOK FROM YOUR STOCK/);
  assert.equal((guidedNotFound.match(/href="\/items\/new\/photo"/g) ?? []).length, 1);
  const notFound = render();
  assert.match(notFound, /<button[^>]*>.*戻る<\/button><h1[^>]*>今日のごはん/);
  assert.doesNotMatch(notFound, /COOK FROM YOUR STOCK|期限が近い食品で、家族の一品。/);
  for (const label of [
    "条件に合う候補が見つかりませんでした",
    "家にある水",
    "確認できた分 6 L・容量不明あり",
    "在庫の水の内容量を確認してください。",
    "要確認",
    "洗浄や湯せんに使う水は別に",
    "ミルクや離乳食",
    "原材料表示",
  ])
    assert.ok(notFound.includes(label), label);
  assert.match(notFound, /href="\/items"/);
  assert.match(notFound, /href="\/items\/new\/photo"/);
  handlers.get("戻る")();
  const start = render();
  assert.match(start, /COOK FROM YOUR STOCK/);
  assert.match(start, /期限が近い食品で、家族の一品。/);
  assert.doesNotMatch(start, /条件に合う候補が見つかりませんでした/);
  assert.equal(calls, 1);
});
