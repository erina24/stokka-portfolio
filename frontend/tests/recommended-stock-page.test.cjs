const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const ts = require("typescript");

function load(relativePath, imports) {
  const source = readFileSync(path.join(__dirname, "..", relativePath), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
    },
  });
  const exports = {};
  vm.runInNewContext(outputText, { exports, require: (name) => imports[name] ?? require(name) });
  return exports;
}

const recommended = load("lib/stock/recommended.ts", {});
const items = [
  { template_id: "milk", name: "粉ミルク", stockpile_group_code: null },
  {
    template_id: "rice",
    name: "ごはん",
    stockpile_group_code: "staple",
    stockpile_group_name: "主食",
  },
  {
    template_id: "water",
    name: "水",
    stockpile_group_code: "water",
    stockpile_group_name: "水・飲み物",
    is_recommended: true,
  },
];

function pageHarness(initialFamily, templates = items) {
  const states = [
    { status: "ready", items: templates, selected: recommended.initialSelection(templates) },
    initialFamily,
  ];
  let index = 0;
  const page = load("app/(recommended-stock)/items/recommended/page.tsx", {
    "next/link": "a",
    "next/image": "img",
    "next/navigation": { useRouter: () => ({}) },
    react: {
      useState: (initial) => {
        const slot = index++;
        if (!(slot in states)) states[slot] = typeof initial === "function" ? initial() : initial;
        return [
          states[slot],
          (value) => {
            states[slot] = typeof value === "function" ? value(states[slot]) : value;
          },
        ];
      },
      useEffect: () => {},
      useRef: (current) => ({ current }),
      useId: () => "test",
    },
    "@/components/onboarding/onboarding.module.css": { default: {} },
    "@/components/onboarding/drafts": {
      readDraft: () => undefined,
      saveDraft: () => {},
      clearDraft: () => {},
    },
    "@/components/onboarding/useOnboarding": {
      useOnboarding: () => ({
        progress: null,
        journal: {},
        registerTemplate: (_id, register) => register(),
      }),
    },
    "@/components/onboarding/OnboardingProgress": { OnboardingProgress: () => null },
    "@/lib/apiClient": {},
    "@/lib/firebase": {},
    "@/lib/stock/api": { STOCK_API_MODE: "api" },
    "@/lib/stock/recommended": recommended,
    "@/components/shared-ui/primitives": {
      Button: ({ variant, ...props }) => React.createElement("button", props),
      LoadingStatus: ({ message }) => React.createElement("div", { role: "status" }, message),
      CategoryIllustration: ({ category }) =>
        React.createElement("img", { src: "/shared-ui/categories/" + category + ".svg", alt: "" }),
    },
    "./recommended.module.css": { default: {} },
    "@/components/shared-ui/shared-ui.module.css": { default: {} },
    "@/app/items/Icon": { Icon: () => null },
  });
  return {
    render() {
      index = 0;
      return page.default();
    },
    finishFamily() {
      states[1] = "ready";
    },
  };
}

function elementsOfType(node, type) {
  if (Array.isArray(node)) return node.flatMap((child) => elementsOfType(child, type));
  if (!node?.props) return [];
  return [...(node.type === type ? [node] : []), ...elementsOfType(node.props.children, type)];
}

for (const status of ["loading", "ready"]) {
  test(`shows all returned categories open and preserves API checks: family ${status}`, () => {
    const page = pageHarness(status);
    const tree = page.render();
    const details = elementsOfType(tree, "details");
    assert.equal(details.length, 3);
    assert.ok(details.every((item) => item.props.open));
    const html = renderToStaticMarkup(tree);
    assert.match(html, /<input[^>]*id="test-water"[^>]*checked=""/);
    assert.doesNotMatch(html, /<input[^>]*id="test-(rice|milk)"[^>]*checked=""/);
  });
}

test("manual category state survives family readiness and leaves selections alone", () => {
  const page = pageHarness("loading");
  const details = elementsOfType(page.render(), "details");
  details[0].props.onToggle({ currentTarget: { open: false } });
  page.finishFamily();
  const ready = page.render();
  assert.equal(elementsOfType(ready, "details")[0].props.open, false);
  assert.ok(
    elementsOfType(ready, "details")
      .slice(1)
      .every((item) => item.props.open),
  );
  assert.equal(elementsOfType(ready, "input").filter((item) => item.props.checked).length, 1);
});

test("category artwork belongs to the summaries only", () => {
  const page = pageHarness("ready", [
    ...items,
    {
      template_id: "fish",
      name: "主菜の例",
      stockpile_group_code: "main_dish",
      stockpile_group_name: "主菜",
    },
    {
      template_id: "bread",
      name: "乾パンの例",
      stockpile_group_code: "ready_to_eat",
      stockpile_group_name: "そのまま食べられる物",
    },
  ]);
  const html = renderToStaticMarkup(page.render());
  assert.match(html, /<summary[^>]*>.*?\/shared-ui\/categories\/fish\.svg.*?主菜.*?<\/summary>/);
  assert.match(
    html,
    /<summary[^>]*>.*?\/recommended-stock\/dry-bread\.svg.*?そのまま食べられる物.*?<\/summary>/,
  );
  assert.match(
    html,
    /<summary[^>]*>.*?\/shared-ui\/categories\/drinks\.svg.*?水・飲み物.*?<\/summary>/,
  );
  for (const [, body] of html.matchAll(/<ul[^>]*>(.*?)<\/ul>/g)) assert.doesNotMatch(body, /<img/);
});
