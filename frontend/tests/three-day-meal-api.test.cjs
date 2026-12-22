const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const ts = require("typescript");
const { createElement } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const frontendRoot = path.join(__dirname, "..");

function loadTypeScriptModule(relativePath, requires, globals = {}) {
  const filename = path.join(frontendRoot, relativePath);
  const code = ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText;
  const exports = {};
  vm.runInNewContext(
    code,
    {
      exports,
      require: (specifier) => {
        assert.ok(specifier in requires, `unexpected import: ${specifier}`);
        return requires[specifier];
      },
      ...globals,
    },
    { filename },
  );
  return exports;
}

class ApiError extends Error {
  constructor(status, code) {
    super("private provider text");
    this.status = status;
    this.code = code;
  }
}

const options = loadTypeScriptModule("lib/stock/options.ts", {});
const today = loadTypeScriptModule("lib/today-meal.ts", { "./stock/options": options });
const domain = loadTypeScriptModule("lib/three-day-meal.ts", { "./today-meal": today });
function loadApi(apiFetch) {
  return loadTypeScriptModule("lib/three-day-meal-api.ts", {
    "./apiClient": { ApiError, apiFetch },
    "./three-day-meal": domain,
  });
}

test("each generation sends only its requested mode and three days once", async () => {
  let calls = 0;
  const api = loadApi(async (path, init) => {
    calls++;
    assert.equal(path, "/v1/meal-plans");
    assert.equal(init.method, "POST");
    const request = JSON.parse(init.body);
    assert.deepEqual(Object.keys(request).sort(), ["days", "mode"]);
    assert.equal(request.days, 3);
    return { body: { mode: request.mode, meals: [], shortages: [] } };
  });
  for (const mode of ["normal", "no_fire", "no_cooking_water"]) {
    assert.equal((await api.generateThreeDayPlan(mode)).mode, mode);
  }
  assert.equal(calls, 3);
});

test("known status and code combinations retain the old result without leaking error text", async () => {
  const previous = { mode: "normal" };
  for (const [status, code, expected] of [
    [401, "UNAUTHORIZED", "UNAUTHORIZED"],
    [404, "ACCOUNT_NOT_INITIALIZED", "ACCOUNT_NOT_INITIALIZED"],
    [409, "FAMILY_NOT_CONFIGURED", "FAMILY_NOT_CONFIGURED"],
    [409, "RECIPE_RESERVATION_EXPIRED", "RECIPE_RESERVATION_EXPIRED"],
    [429, "RECIPE_LIMIT_EXCEEDED", "RECIPE_LIMIT_EXCEEDED"],
    [429, "RECIPE_SLOT_BUSY", "RECIPE_SLOT_BUSY"],
    [502, "AI_OUTPUT_INVALID", "AI_OUTPUT_INVALID"],
    [503, "AUTH_SERVICE_UNAVAILABLE", "AUTH_SERVICE_UNAVAILABLE"],
    [503, "AI_SERVICE_UNAVAILABLE", "AI_SERVICE_UNAVAILABLE"],
    [504, "AI_SERVICE_UNAVAILABLE", "timeout"],
    [500, "RECIPE_SLOT_BUSY", "request_failed"],
  ]) {
    const api = loadApi(async () => {
      throw new ApiError(status, code);
    });
    const result = await domain.loadPlan(api.generateThreeDayPlan, "no_fire", previous);
    assert.equal(result.result, previous);
    assert.equal(result.error, expected);
    assert.ok(domain.threeDayErrorMessage(result.error));
    assert.doesNotMatch(domain.threeDayErrorMessage(result.error), /private provider text/);
  }
});

test("a response for another mode is not adopted", async () => {
  const previous = { mode: "normal" };
  const api = loadApi(async () => ({ body: { mode: "no_cooking_water" } }));
  const result = await domain.loadPlan(api.generateThreeDayPlan, "no_fire", previous);
  assert.equal(result.result, previous);
  assert.equal(result.error, "request_failed");
});

test("only the primary recipe receives the ID of its corresponding meal suggestion", () => {
  assert.equal(domain.planRecipeHref("901", "602"), "/recipes/901?suggestion_id=602&from=disaster");
  assert.equal(domain.planRecipeHref("903"), "/recipes/903?from=disaster");
});

const mock = loadTypeScriptModule(
  "lib/three-day-meal.mock.ts",
  {
    "./three-day-meal": domain,
  },
  { setTimeout: (resolve) => resolve() },
);

async function renderPreview(scenario, selectedMode = "normal", error, shortages) {
  const result = await mock.mockThreeDayPreview(scenario).load("normal");
  if (shortages) result.shortages = shortages;
  const states = [null, selectedMode, 0, { result, error }, false];
  const { ThreeDayPreview } = loadTypeScriptModule(
    "app/suggest/3days/ThreeDayPreview.tsx",
    {
      "next/link": ({ href, children }) => createElement("a", { href }, children),
      "react/jsx-runtime": require("react/jsx-runtime"),
      react: {
        useState: () => [states.shift()],
        useEffect: () => {},
        useId: () => "print-title",
        useRef: (current) => ({ current }),
      },
      "@/components/shared-ui/primitives": { Button: "button", LoadingStatus: () => null },
      "@/components/shared-ui/shared-ui.module.css": {},
      "@/lib/three-day-meal": domain,
      "@/lib/three-day-meal-api": {},
      "@/lib/three-day-meal.mock": mock,
      "@/lib/today-meal": today,
      "@/lib/stock/options": options,
      "../../items/Icon": { Icon: () => null },
      "./three-days.module.css": { controls: "controls", details: "details", day: "day" },
    },
    { process: { env: { NODE_ENV: "production" } } },
  );
  return renderToStaticMarkup(ThreeDayPreview({ apiMode: true }));
}

test("three-day normal mode is labeled consistently even after another mode fails", async () => {
  const html = await renderPreview(undefined, "no_fire", "request_failed");
  assert.match(html, /aria-pressed="false">制限なし<\/button>/);
  assert.match(html, /aria-pressed="true">火を使わない<\/button>/);
  assert.match(html, /表示中の献立は「制限なし」で作成した結果です。/);
  assert.match(html, /制限なし · 家族/);
  assert.match(html, /前回の表示結果を表示しています。/);
});

test("the infant notice stays with the printable result for both empty and nonempty infant stock", async () => {
  const notice =
    /0〜2歳のお子さま向けのメニューは含まれていません。お子さま用のストックを使った場合は、ストック一覧から残量を更新してください。/g;
  assert.doesNotMatch(await renderPreview(undefined), notice);
  for (const scenario of ["baby-empty", "baby-stock"]) {
    const html = await renderPreview(scenario);
    assert.equal([...html.matchAll(notice)].length, 1);
    assert.match(html, /ミルクの量や作り方は、商品の表示を確認してください。/);
    if (scenario === "baby-empty") assert.match(html, /対象の備蓄はありません。/);
  }
});

test("the shared mode labels preserve API keys and use the current wording", () => {
  assert.deepEqual(
    { ...domain.mealModes },
    {
      normal: "制限なし",
      no_fire: "火を使わない",
      no_cooking_water: "調理の水を使わない",
    },
  );
});

const recipeAudience = loadTypeScriptModule("lib/recipe/audience.ts", {
  "../three-day-meal": domain,
});
const recipeFamily = [
  { member_id: "1", age_group: "adult" },
  { member_id: "2", age_group: "elementary" },
  { member_id: "3", age_group: "infant" },
  { member_id: "4", age_group: "preschool" },
];
const recipeModes = [
  ["normal", "制限なしの作り方"],
  ["no_fire", "火を使わない作り方"],
  ["no_cooking_water", "調理の水を使わない作り方"],
];

function renderRecipeDetail({
  mode = "normal",
  memberIds = ["1", "2"],
  members = recipeFamily,
  servings = 1.8,
  withSuggestion = true,
} = {}) {
  const recipe = {
    recipe_id: "100",
    name: "おかゆ",
    cooking_minutes: 10,
    servings: 2,
    cooking_method: "非加熱",
    cooking_water_ml: 0,
    ingredients: [],
    steps: [],
    note: null,
    suggestion: withSuggestion
      ? {
          suggestion_id: "800",
          mode,
          servings,
          member_ids: memberIds,
          stock_uses: [],
          additional_ingredients: [],
          cooking_water_ml: 0,
        }
      : null,
  };
  const states = [recipe, recipeAudience.recipeAudience(memberIds, members), null, false];
  const { RecipeDetailView } = loadTypeScriptModule("app/recipes/[id]/RecipeDetailView.tsx", {
    "next/image": () => null,
    "next/link": () => null,
    "next/navigation": { useRouter: () => ({}) },
    "react/jsx-runtime": require("react/jsx-runtime"),
    react: {
      useState: () => [states.shift()],
      useEffect: () => {},
      useCallback: (callback) => callback,
    },
    "@/app/items/Icon": { Icon: () => null },
    "@/components/cook/CookConfirmDialog": { CookConfirmDialog: () => null },
    "@/lib/recipe/api": { ApiError },
    "@/lib/recipe/audience": recipeAudience,
    "@/lib/recipe/family-members": { getAudienceMembers: async () => members },
    "@/lib/today-meal": today,
    "@/lib/stock/api": { STOCK_API_MODE: "api" },
    "@/lib/stock/expiry": {},
    "./recipe.module.css": {},
  });
  const html = renderToStaticMarkup(
    RecipeDetailView({ recipeId: "100", suggestionId: withSuggestion ? "800" : null }),
  );
  const tagList = html.match(
    /<ul\b[^>]*aria-label="調理時間・人数・作り方"[^>]*>([\s\S]*?)<\/ul>/,
  )?.[1];
  assert.ok(tagList, "recipe metadata tags must be present");
  // Compare each visible tag exactly, allowing decorative SVG markup inside it.
  const tags = [...tagList.matchAll(/<li\b[^>]*>([\s\S]*?)<\/li>/g)].map(([, content]) =>
    content
      .replace(/<svg\b[^>]*>[\s\S]*?<\/svg>/g, "")
      .replace(/<[^>]*>/g, "")
      .trim(),
  );
  return { html, tags };
}

for (const [mode, label] of recipeModes) {
  test(`recipe detail shows ${mode} and the audience instead of fractional servings`, () => {
    const { html, tags } = renderRecipeDetail({ mode });
    assert.deepEqual(tags, ["10分", "大人1人・小学生1人", label]);
    assert.doesNotMatch(html, /1\.8人分/);
  });

  for (const [scenario, input] of [
    ["legacy null member IDs", { memberIds: null }],
    ["empty member IDs", { memberIds: [] }],
    ["unavailable family", { members: null }],
    ["a deleted family member", { memberIds: ["1", "99"] }],
  ]) {
    test(`recipe detail keeps ${mode} but hides the audience for ${scenario}`, () => {
      const { html, tags } = renderRecipeDetail({ mode, ...input });
      assert.deepEqual(tags, ["10分", label]);
      assert.doesNotMatch(html, /1\.8人分|大人\d|小学生\d|未就学児（3歳以上）\d/);
    });
  }
}

test("recipe detail includes preschool children in age order", () => {
  const { tags } = renderRecipeDetail({ memberIds: ["4", "2", "1"], servings: 2.6 });
  assert.deepEqual(tags, [
    "10分",
    "大人1人・小学生1人・未就学児（3歳以上）1人",
    "制限なしの作り方",
  ]);
});

test("recipe master detail without a suggestion still shows registered servings", () => {
  const { tags } = renderRecipeDetail({ withSuggestion: false });
  assert.deepEqual(tags, ["10分", "2人分", "火を使わない"]);
});

test("age labels use only positive counts in age order", () => {
  assert.equal(domain.formatMealAudience({ adult: 2, elementary: 0, preschool: 0 }), "大人2人");
  assert.equal(
    domain.formatMealAudience({ adult: 0, elementary: 0, preschool: 1 }),
    "未就学児（3歳以上）1人",
  );
  assert.equal(
    domain.formatMealAudience({ preschool: 1, elementary: 2, adult: 1 }),
    "大人1人・小学生2人・未就学児（3歳以上）1人",
  );
  assert.equal(domain.formatMealAudience({ adult: 0, elementary: 0, preschool: 0 }), "");
});

test("bad age counts in a main or alternative reject the response and retain the prior result", async () => {
  const previous = await mock.mockThreeDayPreview().load("normal");
  const valid = { adult: 1, elementary: 0, preschool: 0 };
  for (const invalid of [
    undefined,
    null,
    {},
    { adult: 1, elementary: 0 },
    ...["1", -1, 0.5].map((adult) => ({ ...valid, adult })),
  ]) {
    for (const isAlternative of [false, true]) {
      const meal = {
        age_group_counts: isAlternative ? valid : invalid,
        alternatives: [{ age_group_counts: isAlternative ? invalid : valid }],
      };
      const api = loadApi(async () => ({ body: { mode: "normal", meals: [meal], shortages: [] } }));
      const result = await domain.loadPlan(api.generateThreeDayPlan, "normal", previous);
      assert.equal(result.result, previous);
      assert.equal(result.error, "request_failed");
    }
  }
});

test("main and both alternatives display their own proposal-time audience and keep separate links", async () => {
  const html = await renderPreview("audiences", "no_fire", "request_failed");
  assert.match(html, /recipes\/100\?suggestion_id=800[^]*?大人1人・小学生1人/);
  assert.match(html, /href="\/recipes\/901\?from=disaster"[^]*?大人1人/);
  assert.match(html, /href="\/recipes\/902\?from=disaster"[^]*?未就学児（3歳以上）1人/);
  assert.doesNotMatch(html, /1\.8人分|0人/);
  assert.match(html, /前回の表示結果を表示しています/);
  assert.match(html, /家族4人/);
});

test("an infant-only empty plan shows its own household count and notice without a meal audience", async () => {
  const html = await renderPreview("infant-only");
  assert.match(html, /0 \/ 9 食/);
  assert.match(html, /家族1人/);
  assert.match(html, /お子さま向けのメニューは含まれていません/);
  assert.doesNotMatch(html, /大人\d|小学生\d|未就学児（3歳以上）\d/);
});

test("an all-zero audience is valid and does not fall back to servings or household count", async () => {
  const plan = {
    mode: "normal",
    shortages: [],
    meals: [{ age_group_counts: { adult: 0, elementary: 0, preschool: 0 }, alternatives: [] }],
  };
  const api = loadApi(async () => ({ body: plan }));
  assert.equal(await api.generateThreeDayPlan("normal"), plan);
  assert.equal(domain.formatMealAudience(plan.meals[0].age_group_counts), "");
});

test("shortages render only the API messages in their original order", async () => {
  const shortages = [
    {
      stock_name: "さば缶",
      missing_quantity: 1.08,
      unit_code: "can",
      message: "2日目 昼食：さば缶があと2缶必要です",
    },
    { missing_quantity: 0.5, unit_code: "bag", message: "クラッカーがあと1袋必要です" },
    { missing_quantity: 12.5, unit_code: "g", message: "乾麺があと12.5g必要です" },
    {
      missing_quantity: null,
      message: "量を確認してください。調理後に残量を手動で更新してください。",
    },
    { missing_quantity: null, message: "<b>量を確認してください</b>" },
  ];
  const html = await renderPreview("partial", "normal", undefined, shortages);
  const list = html.match(/<h3>不足・確認が必要なもの<\/h3><ul>(.*?)<\/ul>/)?.[1];
  assert.deepEqual(
    [...list.matchAll(/<li>(.*?)<\/li>/g)].map((match) => match[1]),
    [
      ...shortages.slice(0, -1).map(({ message }) => message),
      "&lt;b&gt;量を確認してください&lt;/b&gt;",
    ],
  );
  assert.doesNotMatch(await renderPreview("success"), /不足・確認が必要なもの/);
  assert.match(await renderPreview("empty"), /0 \/ 9 食/);
  assert.match(html, /7 \/ 9 食/);
});

test("invalid shortage messages reject the new response and retain the previous plan", async () => {
  const previous = await mock.mockThreeDayPreview().load("normal");
  for (const message of [undefined, null, "", "   "]) {
    const api = loadApi(async () => ({ body: { ...previous, shortages: [{ message }] } }));
    const result = await domain.loadPlan(api.generateThreeDayPlan, "normal", previous);
    assert.equal(result.result, previous);
    assert.equal(result.error, "request_failed");
  }
});

test("the disaster menu renders all three days as disclosures and opens only the first day initially", async () => {
  const html = await renderPreview("partial");
  assert.match(html, /災害時のメニュー/);
  assert.equal([...html.matchAll(/<details class="day"/g)].length, 3);
  assert.match(html, /<details class="day" open=""><summary>1日目/);
  assert.match(html, /<details class="day"><summary>2日目/);
  assert.match(html, /<details class="day"><summary>3日目/);
  assert.match(html, /ストックが不足しています/);
  assert.match(html, /条件に合う候補がありません/);
  assert.doesNotMatch(html, /<table/);
});

test("water summary and disaster advice retain all details in initially closed disclosures", async () => {
  const html = await renderPreview("partial");
  assert.match(html, /水の目安.*家族2人 × 3日分：<strong>18 L/);
  assert.match(html, /<details[^>]*><summary>水の量・内訳を確認/);
  assert.match(html, /<details[^>]*><summary>災害時の注意/);
  assert.match(html, /ストックの内容量を確認してください。/);
  assert.match(html, /調理水で確認できた分/);
  assert.match(html, /ミルク・離乳食.*停電したとき/);
});

test("every meal slot has an SVG badge with its accessible time, including unfilled slots", async () => {
  const html = await renderPreview("empty");
  for (const label of ["朝食", "昼食", "夕食"]) {
    assert.equal(
      [
        ...html.matchAll(
          new RegExp('role="img" aria-label="' + label + '"><svg[^>]*aria-hidden="true"', "g"),
        ),
      ].length,
      3,
    );
  }
  assert.equal([...html.matchAll(/朝・昼・晩/g)].length, 3);
});
