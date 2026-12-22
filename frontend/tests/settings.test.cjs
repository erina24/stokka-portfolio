const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const test = require("node:test");
const { runInNewContext } = require("node:vm");
const ts = require("typescript");

function render(file, mode, props = {}, pathname = "/settings", nodeEnv = "production") {
  const jsx = (type, elementProps) => ({ type, props: elementProps });
  const source = ts.transpileModule(readFileSync(file, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  runInNewContext(source, {
    exports,
    process: { env: { NODE_ENV: nodeEnv } },
    require(id) {
      if (id === "react/jsx-runtime") return { jsx, jsxs: jsx, Fragment: "fragment" };
      if (id === "@/lib/stock/api") return { STOCK_API_MODE: mode };
      if (id === "next/navigation") return { usePathname: () => pathname };
      if (id.endsWith(".css")) return { default: {} };
      return {
        default: "Link",
        Icon: "Icon",
        StockAuth: "StockAuth",
        StockShell: "StockShell",
        ItemsFrame: "ItemsFrame",
        ExistingScreenFrame: "ExistingScreenFrame",
        AppFrame: "AppFrame",
        AppHeader: "AppHeader",
        BottomNav: "BottomNav",
        LogoutButton: "LogoutButton",
        SavedToast: "SavedToast",
      };
    },
  });
  const elements = [];
  function walk(node) {
    if (Array.isArray(node)) return node.forEach(walk);
    if (!node?.props) return;
    elements.push(node);
    walk(node.props.header);
    walk(node.props.navigation);
    walk(node.props.legacy);
    walk(node.props.children);
  }
  walk(
    (exports.default ?? exports.StockShell ?? exports.ExistingScreenFrame ?? exports.ItemsFrame)(
      props,
    ),
  );
  return elements;
}

test("settings lists the three feature links without a cover link and keeps logout separate", () => {
  const elements = render("app/settings/page.tsx", "api");
  assert.deepEqual(
    elements.filter((node) => node.type === "Link").map(({ props }) => props.href),
    ["/family", "/plans", "/sources"],
  );
  const rowLabels = elements
    .filter(({ type }) => type === "Link" || type === "LogoutButton")
    .map(({ props }) => props.children[1].props.children);
  assert.deepEqual(rowLabels, ["家族設定", "プランと利用状況", "情報の出典", "ログアウト"]);
  const logout = elements.find(({ type }) => type === "LogoutButton");
  assert.equal(logout.props.children[0].type, "svg");
  assert.equal(logout.props.children[0].props["aria-hidden"], "true");
  // 「準備中」の行は、もうない(全部の画面ができた)
  assert.equal(elements.filter(({ type, props }) => type === "button" && props.disabled).length, 0);
  assert.equal(elements.filter(({ type }) => type === "LogoutButton").length, 1);
  // 家族の条件を直して設定にもどったときの「保存しました」(SavedToast)を置いている
  assert.equal(elements.filter(({ type }) => type === "SavedToast").length, 1);
  assert.equal(
    render("app/settings/page.tsx", "mock").some(({ type }) => type === "LogoutButton"),
    false,
  );
});

test("inventory keeps its current shell while settings opts into the new frame", () => {
  const items = render("app/items/layout.tsx", "api");
  const settings = render("app/settings/layout.tsx", "api");
  assert.ok(items.some(({ type }) => type === "StockShell"));
  assert.ok(
    settings.some(({ type, props }) => type === "ExistingScreenFrame" && props.settingsCurrent),
  );
  for (const section of ["items", "settings"]) {
    const shell = render("app/items/StockShell.tsx", "api", { section });
    assert.ok(shell.some(({ type }) => type === "StockAuth"));
    assert.ok(shell.some(({ props }) => props.href === "/settings"));
    assert.ok(shell.some(({ type }) => type === "LogoutButton"));
    assert.ok(
      shell.some(({ type, props }) => type === "Link" && props.href === "/items/new/photo"),
    );
    assert.ok(
      !shell.some(({ type, props }) => type === "button" && props.className === "rs-photo-btn"),
    );
  }
});

test("mock mode keeps photo registration unavailable", () => {
  const shell = render("app/items/StockShell.tsx", "mock");
  assert.ok(!shell.some(({ props }) => props.href === "/items/new/photo"));
  assert.ok(
    shell.some(
      ({ type, props }) =>
        type === "button" && props.className === "rs-photo-btn" && props.disabled,
    ),
  );
});

test("approved screens use the shared frame and keep the auth gate", () => {
  const suggest = render("app/suggest/layout.tsx", "api");
  assert.ok(suggest.some(({ type }) => type === "ExistingScreenFrame"));
  const shell = render("app/ExistingScreenFrame.tsx", "api", {
    allowIncompleteFamily: true,
    settingsCurrent: true,
  });
  assert.ok(shell.some(({ type, props }) => type === "StockAuth" && props.allowIncompleteFamily));
  const header = shell.find(({ type }) => type === "AppHeader");
  assert.equal(header.props.homeHref, "/items");
  assert.equal(header.props.settingsHref, "/settings");
  assert.equal(header.props.settingsCurrent, true);
  assert.ok(!shell.some(({ type }) => type === "LogoutButton"));
});

test("the frame maps existing destinations and a single current section in API mode", () => {
  const cases = [
    ["/items", "stock"],
    ["/items/123", "stock"],
    ["/shopping-list", "stock"],
    ["/items/new", "register"],
    ["/items/new/photo", "register"],
    ["/items/templates", "register"],
    ["/suggest", "recipes"],
    ["/recipes/123", "recipes"],
    ["/suggest/3days", "disaster"],
    ["/settings", undefined],
    ["/items/newer", "stock"],
  ];
  for (const [path, current] of cases) {
    const shell = render("app/ExistingScreenFrame.tsx", "api", {}, path);
    const nav = shell.find(({ type }) => type === "BottomNav");
    assert.equal(nav.props.current, current, path);
    assert.deepEqual(
      { ...nav.props.destinations },
      {
        stock: "/items",
        register: "/items/new/photo",
        recipes: "/suggest",
        disaster: "/suggest/3days",
      },
    );
  }
});

test("a recipe opened from the disaster menu keeps the disaster tab selected", () => {
  for (const [current, expected] of [
    ["disaster", "disaster"],
    ["recipes", "recipes"],
    [undefined, "recipes"],
  ]) {
    const shell = render("app/ExistingScreenFrame.tsx", "api", { current }, "/recipes/123");
    const nav = shell.find(({ type }) => type === "BottomNav");
    assert.equal(nav.props.current, expected, String(current));
  }
});

test("the frame keeps mock registration manual and exposes meal previews only in development", () => {
  for (const env of ["development", "production"]) {
    const shell = render("app/ExistingScreenFrame.tsx", "mock", {}, "/settings", env);
    const nav = shell.find(({ type }) => type === "BottomNav");
    assert.equal(nav.props.destinations.register, "/items/new");
    assert.equal(nav.props.destinations.recipes, env === "development" ? "/suggest" : undefined);
    assert.equal(
      nav.props.destinations.disaster,
      env === "development" ? "/suggest/3days" : undefined,
    );
  }
});

test("the stock list, registration, templates and edit routes replace the legacy stock frame", () => {
  const layout = render("app/items/layout.tsx", "api");
  assert.ok(layout.some(({ type }) => type === "ItemsFrame"));
  for (const route of [
    "/items/new",
    "/items/new/photo",
    "/items",
    "/items/templates",
    "/items/123",
    "/items/123/extra",
    "/home",
    "/family",
    "/recipes/123",
  ]) {
    const usingRegistrationFrame =
      route === "/items" ||
      route === "/items/new" ||
      route === "/items/new/photo" ||
      route === "/items/templates" ||
      route === "/items/123";
    const child = { type: "content", props: {} };
    const legacy = { type: "legacy", props: { children: child } };
    const tree = render("app/items/ItemsFrame.tsx", "api", { children: child, legacy }, route);
    assert.equal(tree[0].type, usingRegistrationFrame ? "ExistingScreenFrame" : "legacy", route);
    assert.equal(tree.filter(({ type }) => type === "content").length, 1, route);
  }
});
