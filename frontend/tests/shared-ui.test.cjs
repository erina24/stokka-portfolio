const assert = require("node:assert/strict");
const { existsSync, readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const frontend = path.join(__dirname, "..");

function load(relativePath) {
  const filename = path.join(frontend, relativePath);
  const code = ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const module = { exports: {} };
  new Function("require", "module", "exports", code)(
    (name) => {
      if (name.endsWith(".module.css")) return { default: new Proxy({}, { get: (_, key) => key }) };
      if (name === "@/app/items/Icon") return { Icon: ({ name }) => name };
      if (name === "next/link") {
        return { default: ({ prefetch, ...props }) => React.createElement("a", props) };
      }
      if (name.startsWith("./"))
        return load(
          path.relative(frontend, path.resolve(path.dirname(filename), name)) +
            (name === "./categories" ? ".ts" : ".tsx"),
        );
      return require(name);
    },
    module,
    module.exports,
  );
  return module.exports;
}

const render = (Component, props) => renderToStaticMarkup(React.createElement(Component, props));

test("buttons use native disabled behavior and default to type=button", () => {
  const { Button, IconButton } = load("components/shared-ui/primitives.tsx");
  assert.match(render(Button, { disabled: true, children: "登録" }), /type="button"[^>]*disabled/);
  assert.match(render(IconButton, { label: "設定" }), /aria-label="設定"/);
});

test("input descriptions and errors are associated with the labeled control", () => {
  const { TextField } = load("components/shared-ui/primitives.tsx");
  const html = render(TextField, {
    id: "name",
    label: "品名",
    description: "説明",
    error: "入力エラー",
  });
  assert.match(html, /for="name"/);
  assert.match(html, /aria-describedby="name-description name-error"/);
  assert.match(html, /aria-invalid="true"/);
  assert.doesNotMatch(render(TextField, { label: "品名" }), /aria-invalid|aria-describedby/);
});

test("loading status keeps its live region mounted while idle", () => {
  const { LoadingStatus } = load("components/shared-ui/primitives.tsx");
  assert.match(
    render(LoadingStatus, { message: "写真を読み取り中" }),
    /role="status".*写真を読み取り中/,
  );
  assert.match(render(LoadingStatus, {}), /role="status"/);
});

test("prominent loading opts in without changing the default or live region", () => {
  const { LoadingStatus } = load("components/shared-ui/primitives.tsx");
  assert.match(
    render(LoadingStatus, { variant: "prominent", message: "商品名と期限を確認しています" }),
    /class="status prominent" role="status".*aria-hidden="true".*商品名と期限を確認しています/,
  );
  assert.match(
    render(LoadingStatus, { variant: "prominent" }),
    /class="status prominent" role="status"><\/div>/,
  );
  assert.match(render(LoadingStatus, { message: "処理中" }), /class="status" role="status"/);
});

test("navigation highlights only the supplied section and does not link missing destinations", () => {
  const { BottomNav } = load("components/shared-ui/navigation.tsx");
  const html = render(BottomNav, {
    current: "register",
    destinations: { register: "/items/new/photo" },
  });
  assert.match(html, /href="\/items\/new\/photo"[^>]*aria-current="page"[^>]*>camera/);
  assert.equal((html.match(/aria-current=/g) || []).length, 1);
  assert.equal((html.match(/aria-disabled="true"/g) || []).length, 3);
});

test("registration shares the same tab styling in both states", () => {
  const { BottomNav } = load("components/shared-ui/navigation.tsx");
  const destinations = { stock: "/items", register: "/items/new/photo" };
  const stock = render(BottomNav, { destinations, current: "stock" });
  const register = render(BottomNav, { destinations, current: "register" });
  assert.match(stock, /href="\/items\/new\/photo" class="tab">camera/);
  assert.match(register, /href="\/items\/new\/photo" class="tab" aria-current="page">camera/);
});

test("shared header renders the mock gear and preserves settings location", () => {
  const { AppHeader } = load("components/shared-ui/navigation.tsx");
  const html = render(AppHeader, { settingsHref: "/settings", settingsCurrent: true });
  assert.match(html, /href="\/settings"[^>]*aria-label="設定"[^>]*aria-current="page"/);
  assert.match(html, /<svg[^>]*aria-hidden="true"[^>]*>.*M9\.671 4\.136/);
  assert.match(html, /<circle cx="12" cy="12" r="3"/);
});

test("all existing major categories have artwork and unknown values fall back safely", () => {
  const { CategoryIllustration } = load("components/shared-ui/primitives.tsx");
  const { FALLBACK_OPTIONS } = load("lib/stock/options.ts");
  const { categoryLabels } = load("components/shared-ui/categories.ts");
  const codes = Object.keys(categoryLabels);
  assert.equal(codes.length, 11);
  for (const { code } of FALLBACK_OPTIONS.major_categories) assert.ok(codes.includes(code));
  for (const code of codes) {
    assert.ok(existsSync(path.join(frontend, "public/shared-ui/categories", code + ".svg")));
    assert.ok(render(CategoryIllustration, { category: code }).includes("/" + code + ".svg"));
  }
  for (const category of [undefined, "unknown", "__proto__"]) {
    assert.match(render(CategoryIllustration, { category }), /\/other\.svg/);
  }
});

test("confirmation renders a named native dialog with safe default action", () => {
  const { ConfirmDialog } = load("components/shared-ui/ConfirmDialog.tsx");
  const html = render(ConfirmDialog, {
    title: "登録しますか？",
    triggerLabel: "確認",
    confirmLabel: "登録",
    onConfirm() {},
  });
  assert.match(html, /<dialog[^>]*aria-labelledby=/);
  assert.match(html, /method="dialog"/);
  assert.match(html, /value="cancel"[^>]*>キャンセル/);
  assert.match(html, /value="confirm"[^>]*>登録/);
});
