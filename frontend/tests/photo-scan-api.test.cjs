const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const ts = require("typescript");

const frontendRoot = path.join(__dirname, "..");

function loadTypeScriptModule(relativePath, requires, globals = {}) {
  const filename = path.join(frontendRoot, relativePath);
  const code = ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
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

function loadApiClient(fetchImpl, currentUser = null) {
  return loadTypeScriptModule(
    "lib/apiClient.ts",
    {},
    {
      process: { env: { NEXT_PUBLIC_API_BASE_URL: "http://localhost:8000" } },
      FormData,
      fetch: fetchImpl,
      require: () => ({ auth: { currentUser } }),
    },
  );
}

function loadStockScan(apiFetch, ApiError) {
  return loadTypeScriptModule("lib/stockScan.ts", {
    "./apiClient": { apiFetch, ApiError },
  });
}

test("apiFetch sends FormData directly with a Firebase bearer and no manual content type", async () => {
  const photos = new FormData();
  photos.append("front_image", new Blob(["local fixture"], { type: "image/jpeg" }), "front.jpg");
  const getIdToken = async () => "test-only-token";
  let received;
  const api = loadApiClient(
    async (url, init) => {
      received = { url: String(url), init };
      return Response.json({
        status: "unreadable",
        candidate: null,
        review_fields: [],
        message: "確認",
      });
    },
    { getIdToken },
  );

  await api.apiFetch("/v1/stocks/scan", { method: "POST", body: photos });

  assert.equal(received.url, "http://localhost:8000/v1/stocks/scan");
  assert.equal(received.init.method, "POST");
  assert.equal(received.init.body, photos);
  assert.equal(received.init.headers.Authorization, "Bearer test-only-token");
  assert.equal(received.init.headers["Content-Type"], undefined);
});

test("photo scan helper uses the direct endpoint and preserves candidate and review fields", async () => {
  const photos = new FormData();
  photos.append("front_image", "local fixture");
  const result = {
    status: "needs_review",
    candidate: { name: "豆の缶", quantity: 2, unit_code: "box", expires_on: null },
    review_fields: ["expires_on"],
    message: "内容を確認してください",
  };
  let call;
  const scan = loadStockScan(
    async (pathName, init) => {
      call = { pathName, init };
      return { status: 200, body: result };
    },
    class ApiError extends Error {},
  );

  assert.deepEqual(await scan.scanStockPhotos(photos), result);
  assert.equal(call.pathName, "/v1/stocks/scan");
  assert.equal(call.init.method, "POST");
  assert.equal(call.init.body, photos);
});

test("sends both original files and the rotation flag without browser decoding", async () => {
  const photos = new FormData();
  const front = new File(["side"], "side.heic", { type: "image/heic" });
  const back = new File(["lid"], "lid.heif", { type: "image/heif" });
  photos.set("front_image", front);
  photos.set("back_image", back);
  photos.set("front_rotation", "270");
  photos.set("back_rotation", "0");
  const scan = loadStockScan(
    async (_, init) => {
      assert.equal(init.body.get("front_image"), front);
      assert.equal(init.body.get("back_image"), back);
      assert.equal(init.body.get("front_rotation"), "270");
      assert.equal(init.body.get("back_rotation"), "0");
      return { body: {} };
    },
    class ApiError extends Error {},
  );

  await scan.scanStockPhotos(photos);
});

test("ApiError response message is preserved for the photo error alert", async () => {
  const api = loadApiClient(async () =>
    Response.json(
      { error: { code: "UNAUTHORIZED", message: "ログインしてください", details: [] } },
      { status: 401 },
    ),
  );
  const scan = loadStockScan(api.apiFetch, api.ApiError);
  const message = "ログインしてください";
  await assert.rejects(api.apiFetch("/v1/stocks/scan"), (error) => {
    assert.ok(error instanceof api.ApiError);
    assert.equal(scan.scanErrorMessage(error), message);
    return true;
  });
  assert.match(scan.scanErrorMessage(new Error("network detail")), /再試行|手入力/);
});

test("photo form calls the shared direct-send helper, not the Next.js scan route", () => {
  const page = readFileSync(path.join(frontendRoot, "app/items/new/page.tsx"), "utf8");
  assert.match(page, /scanStockPhotos\(photos\)/);
  assert.match(page, /scanErrorMessage\(error\)/);
  assert.match(page, /formWithPhotoCandidate/);
  assert.match(page, /review: result.review_fields/);
  assert.match(page, /result\.status === "unreadable"/);
  assert.doesNotMatch(page, /fetch\(["']\/api\/stocks\/scan/);
});

test("photo review flags are shown beside fields without replacing all-field confirmation", () => {
  const page = readFileSync(path.join(frontendRoot, "app/items/new/page.tsx"), "utf8");
  assert.match(page, /reviewFields\.has\(key\)/);
  assert.match(page, /id=\{\x60\$\{key\}-review\x60\}/);
  assert.match(page, /aria-describedby.*descriptions/);
  assert.match(page, /photoNeedsConfirmation/);
  assert.match(page, /「要確認」以外も含め、すべての項目/);
});

test("supported photo payloads reach save without the temporary preparation guards", () => {
  const page = readFileSync(path.join(frontendRoot, "app/items/new/page.tsx"), "utf8");
  assert.doesNotMatch(page, /既定の小分類だけで「そのほか」を登録する機能は準備中/);
  assert.doesNotMatch(page, /期限なしの備蓄を一覧に表示する機能は準備中/);
  assert.match(page, /payload\.expires_on !== null && payload\.expires_on < todayInTokyo\(\)/);
});

test("photo size guidance and HTTP 413 use MB in the display", () => {
  const page = readFileSync(path.join(frontendRoot, "app/items/new/page.tsx"), "utf8");
  assert.match(page, /1枚20MBまで/);
  const api = loadApiClient(async () => new Response());
  const scan = loadStockScan(api.apiFetch, api.ApiError);
  assert.match(
    scan.scanErrorMessage(new api.ApiError(413, "PAYLOAD_TOO_LARGE", "20 MiB")),
    /20MBまで/,
  );
});

test("the photo picker tells users to choose a readable orientation and has no rotation controls", () => {
  const page = readFileSync(path.join(frontendRoot, "app/items/new/page.tsx"), "utf8");
  assert.match(page, /商品名や期限が読める向きの写真を選んでください。/);
  assert.doesNotMatch(page, /-rotation|_rotation/);
  assert.match(page, /年月のみで入力/);
  assert.doesNotMatch(page, /日がわからない/);
});

test("photo registration uses shared loading status and exposes both alternative paths", () => {
  const page = readFileSync(path.join(frontendRoot, "app/items/new/page.tsx"), "utf8");
  assert.match(page, /<LoadingStatus/);
  assert.match(page, /<PhotoPicker/);
  assert.match(page, /食品から選ぶ/);
  assert.match(page, /手入力する/);
});

test("photo picker offers a camera hint and a standard file chooser", () => {
  const picker = readFileSync(
    path.join(frontendRoot, "app/items/new/photo/PhotoPicker.tsx"),
    "utf8",
  );
  assert.match(picker, /写真を撮る/);
  assert.match(picker, /アルバムから選ぶ/);
  assert.match(picker, /setAttribute\("capture", "environment"\)/);
  assert.match(picker, /removeAttribute\("capture"\)/);
  assert.match(picker, /追加する/);
});

function renderPhotoPicker({ disabled, open }) {
  const filename = path.join(frontendRoot, "app/items/new/photo/PhotoPicker.tsx");
  const code = ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const calls = [];
  const dialog = {
    open,
    close() {
      calls.push("close");
      this.open = false;
    },
  };
  const input = {
    click() {
      calls.push("picker");
    },
    setAttribute() {},
    removeAttribute() {},
  };
  const refs = [input, dialog];
  const exports = {};
  const jsx = (type, props) => ({ type, props });
  vm.runInNewContext(code, {
    exports,
    require(name) {
      if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
      if (name === "react")
        return {
          useId: () => "picker",
          useRef: () => ({ current: refs.shift() }),
          useState: () => [undefined, () => {}],
          useEffect: (effect) => effect(),
        };
      if (name.endsWith(".css")) return { default: {} };
      return { Button: "button", Icon: "svg" };
    },
  });
  const children = exports.PhotoPicker({ side: "front", disabled, onRemove() {} }).props.children;
  return { calls, choices: children.find((child) => child?.type === "dialog").props.children };
}

test("hidden photo-source buttons cannot open a different input", () => {
  const { calls, choices } = renderPhotoPicker({ disabled: false, open: false });
  choices[1].props.onClick();
  assert.deepEqual(calls, []);
});

test("a photo source dialog closes when the form is locked", () => {
  const { calls } = renderPhotoPicker({ disabled: true, open: true });
  assert.deepEqual(calls, ["close"]);
});
