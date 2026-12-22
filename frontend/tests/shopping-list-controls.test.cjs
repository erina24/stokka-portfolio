const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

const jsx = (type, props) => ({ type, props });
function load(relative, imports = {}) {
  const filename = path.join(__dirname, "..", relative);
  const code = ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
    },
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, require: (name) => imports[name], Intl });
  return exports;
}
const domain = load("lib/shopping-list.ts");
const saved = {
  days: 3,
  status: "saved",
  can_recalculate: true,
  calculated_at: "2026-12-05T23:30:00Z",
  items: [],
  unclassified_stocks: [],
};
const absent = { ...saved, status: "not_created", calculated_at: null };
const fail = (code) => {
  throw new domain.ShoppingError(code);
};
const confirm = "保存済みリストを確認する";

function screen(source) {
  const slots = [];
  let cursor = 0;
  let initialEffect;
  const { ShoppingListPreview } = load("app/shopping-list/ShoppingListPreview.tsx", {
    "react/jsx-runtime": { jsx, jsxs: jsx, Fragment: Symbol() },
    "next/link": "a",
    "../items/Icon": { Icon: "svg" },
    "@/components/shared-ui/primitives": {
      Button: (props) => jsx("button", props),
      CategoryIllustration: ({ category = "other" }) =>
        jsx("img", { src: `/shared-ui/categories/${category}.svg`, alt: "" }),
      LoadingStatus: "div",
    },
    react: {
      useState(initial) {
        const i = cursor++;
        if (!(i in slots)) slots[i] = typeof initial === "function" ? initial() : initial;
        return [slots[i], (value) => (slots[i] = value)];
      },
      useId: () => "detail-title",
      useRef(value) {
        const i = cursor++;
        return (slots[i] ??= { current: value });
      },
      useCallback: (fn) => fn,
      useEffect: (fn) => {
        initialEffect ??= fn;
      },
    },
    "@/lib/shopping-list": domain,
    "@/lib/shopping-list-api": { shoppingListApi: source },
    "@/components/shared-ui/shared-ui.module.css": {},
    "./shopping-list.module.css": {},
  });
  function nodes() {
    cursor = 0;
    const found = [];
    function visit(node) {
      if (Array.isArray(node)) return node.forEach(visit);
      if (!node?.props) return;
      found.push(node);
      visit(typeof node.type === "function" ? node.type(node.props) : node.props.children);
    }
    visit(ShoppingListPreview({ apiMode: true }));
    return found;
  }
  const button = (text) =>
    nodes().find((n) => n.type === "button" && [n.props.children].flat(Infinity).includes(text));
  const settle = () => new Promise((resolve) => setImmediate(resolve));
  return {
    button,
    nodes,
    async open() {
      nodes();
      initialEffect();
      await settle();
    },
    async click(text, count = 1) {
      const node = button(text);
      assert.ok(node && !node.props.disabled, text);
      for (let i = 0; i < count; i++) node.props.onClick();
      await settle();
    },
  };
}

test("saved and not-created screens show only explicit writes; synchronous repeated clicks send one POST", async () => {
  let writes = 0;
  const ui = screen({
    get: async () => absent,
    calculate: async () => {
      writes++;
      return saved;
    },
  });
  await ui.open();
  assert.equal(ui.button("再読み込み"), undefined);
  assert.equal(ui.button(confirm), undefined);
  await ui.click("リストを作る", 2);
  assert.equal(writes, 1);
  assert.equal(ui.button(confirm), undefined);
  await ui.click("リストを更新する", 2);
  assert.equal(writes, 2);
});

test("lost update retains the saved timestamp until confirmation GET succeeds, even after another failure", async () => {
  let reads = 0,
    writes = 0;
  const ui = screen({
    get: async () => {
      reads++;
      if (reads === 2) fail("network");
      return reads === 1 ? saved : absent;
    },
    calculate: async () => {
      writes++;
      fail("INTERNAL_SERVER_ERROR");
    },
  });
  await ui.open();
  await ui.click("リストを更新する");
  assert.equal(ui.button("リストを更新する").props.disabled, true);
  assert.equal(ui.nodes().find((n) => n.type === "time").props.dateTime, saved.calculated_at);
  await ui.click(confirm);
  assert.equal(ui.button("リストを更新する").props.disabled, true);
  await ui.click(confirm);
  assert.equal(ui.button(confirm), undefined);
  assert.ok(ui.button("リストを作る"));
  assert.equal(reads, 3);
  assert.equal(writes, 1);
});

test("network GET failures offer GET only; known API errors keep their dedicated handling", async () => {
  let reads = 0;
  const ui = screen({
    get: async () => {
      if (++reads === 1) fail("network");
      return saved;
    },
    calculate: async () => assert.fail("unexpected POST"),
  });
  await ui.open();
  await ui.click(confirm);
  assert.equal(reads, 2);
  assert.equal(ui.button(confirm), undefined);
  for (const code of [
    "UNAUTHORIZED",
    "PAID_FEATURE_REQUIRED",
    "FAMILY_NOT_CONFIGURED",
    "VALIDATION_ERROR",
    "AUTH_SERVICE_UNAVAILABLE",
  ]) {
    const rejected = screen({ get: async () => fail(code) });
    await rejected.open();
    assert.equal(rejected.button(confirm), undefined, code);
  }
});

test("water uses exact integer milliliters even near the safe integer limit", () => {
  for (const [value, expected] of [
    [27000, "27 L"],
    [1500, "1.5 L"],
    [1, "0.001 L"],
    [0, "0 L"],
    [Number.MAX_SAFE_INTEGER, "9,007,199,254,740.991 L"],
    [null, "不明"],
  ])
    assert.equal(domain.formatAmount(value, "ml", "不明"), expected);
  assert.equal(domain.formatAmount(2, "meal", "不明"), "2食");
  assert.equal(domain.formatAmount(2, "times", "不明"), "2回");
});

test("shortage cards preserve each unit and hide the internal portion coefficient", async () => {
  const ui = screen({
    get: async () => ({
      ...saved,
      member_count: 2,
      total_portion: 1.8,
      items: [
        ["water", "水", "ml", 1500, 500],
        ["staple", "主食", "meal", 4, 4],
        ["ready_to_eat", "そのまま食べられる物", "times", 2, 2],
        ["unrecognized", "別の分類", "meal", 1, null],
      ].map(([code, name, unit, required, shortage]) => ({
        stockpile_group_code: code,
        stockpile_group_name: name,
        amount_unit: unit,
        required_amount: required,
        stock_amount: shortage === null ? null : required - shortage,
        shortage_amount: shortage,
        stock_unknown_reasons: shortage === null ? ["bulk_remaining"] : [],
      })),
    }),
    calculate: async () => assert.fail("unexpected POST"),
  });
  await ui.open();
  const nodes = ui.nodes();
  for (const label of ["目安・家にある数を見る", "計算時に家にあった量"]) {
    assert.ok(
      nodes.some((node) => node.props.children === label),
      label,
    );
  }
  const timing = "家にある量は、記載の計算日時時点のものです。";
  assert.equal(
    nodes.filter((node) => node.type === "p" && String(node.props.children).startsWith(timing))
      .length,
    5,
  );
  assert.ok(nodes.some((node) => node.type === "svg" && node.props["aria-hidden"] === "true"));

  assert.equal(nodes.filter((node) => node.props["aria-haspopup"] === "dialog").length, 4);
  assert.equal(nodes.filter((node) => node.type === "dialog").length, 4);
  for (const label of ["あと0.5 L不足", "あと4食不足", "あと2回不足", "量を確認"]) {
    assert.ok(
      nodes.some((node) => node.props.children === label),
      label,
    );
  }
  assert.deepEqual(
    nodes.filter((node) => node.type === "img").map((node) => [node.props.src, node.props.alt]),
    [
      ["/shared-ui/categories/drinks.svg", ""],
      ["/shared-ui/categories/staple.svg", ""],
      ["/recommended-stock/dry-bread.svg", ""],
      ["/shared-ui/categories/other.svg", ""],
    ],
  );
  assert.ok(!nodes.some((node) => node.props.children === "食事の人数係数"));
  assert.ok(nodes.some((node) => node.props.children === "大袋の残量を換算できません。"));
});
