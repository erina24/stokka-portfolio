const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

function render(file, component, env, props, state = {}) {
  const filename = path.join(__dirname, "../app", file);
  const code = ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
    },
  }).outputText;
  const Link = Symbol("Link");
  const jsx = (type, props) => ({ type, props });
  const exports = {};
  let index = 0;
  const imports = {
    "next/link": Link,
    "react/jsx-runtime": { jsx, jsxs: jsx, Fragment: Symbol("Fragment") },
    react: {
      useState(initial) {
        const slot = index++;
        return [state[slot] ?? (typeof initial === "function" ? initial() : initial)];
      },
      useRef: (value) => ({ current: value }),
      useCallback: (fn) => fn,
      useEffect: () => {},
    },
    "@/lib/stock/api": { STOCK_API_MODE: env.NEXT_PUBLIC_STOCK_API },
    "@/lib/stock/expiry": { todayInTokyo: () => "" },
    "@/lib/today-meal.mock": { mockTodayPreview: () => ({ previous: null }) },
    "@/lib/three-day-meal.mock": { mockThreeDayPreview: () => ({}) },
    "@/lib/three-day-meal": { mealModes: {} },
  };
  vm.runInNewContext(code, {
    exports,
    process: { env },
    require: (specifier) => imports[specifier] ?? {},
  });
  const links = [];
  function walk(node) {
    if (Array.isArray(node)) return node.forEach(walk);
    if (node?.type === Link) links.push(node.props.href);
    if (node?.props) walk(node.props.children);
  }
  walk(exports[component](props));
  return links;
}

for (const [nodeEnv, mode, available] of [
  ["production", "api", true],
  ["development", "mock", true],
  ["production", "mock", false],
]) {
  const env = { NODE_ENV: nodeEnv, NEXT_PUBLIC_STOCK_API: mode };
  const props = { apiMode: mode === "api" };
  for (const [file, name, destination, state] of [
    ["home/HomeView.tsx", "HomeView", "/suggest", {}],
    [
      "suggest/3days/ThreeDayPreview.tsx",
      "ThreeDayPreview",
      "/shopping-list",
      {
        3: { result: { mode: "normal" } },
      },
    ],
  ]) {
    test(`${nodeEnv} ${mode}: ${name} links to ${destination} only when available`, () => {
      assert.equal(render(file, name, env, props, state).includes(destination), available);
    });
  }
}
