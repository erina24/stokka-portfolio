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

class ApiError extends Error {
  constructor(status, code) {
    super("private test string");
    this.status = status;
    this.code = code;
  }
}

const domain = loadTypeScriptModule("lib/shopping-list.ts", {}, { Intl });
function loadApi(apiFetch) {
  return loadTypeScriptModule("lib/shopping-list-api.ts", {
    "./apiClient": { ApiError, apiFetch },
    "./shopping-list": domain,
  }).shoppingListApi;
}

test("GET reads by day and POST only sends the requested days", async () => {
  const requests = [];
  const api = loadApi(async (url, init) => {
    requests.push([url, init.method, init.body]);
    return {
      body: {
        days: init.body ? JSON.parse(init.body).days : Number(url.at(-1)),
        shopping_list_id: "991234567891234567",
      },
    };
  });
  for (const days of [3, 7]) {
    const request = await api.get(days);
    assert.equal(request.days, days);
    assert.equal(request.shopping_list_id, "991234567891234567");
    assert.equal((await api.calculate(days)).days, days);
  }
  assert.deepEqual(requests, [
    ["/v1/shopping-lists?days=3", "GET", undefined],
    ["/v1/shopping-lists", "POST", '{"days":3}'],
    ["/v1/shopping-lists?days=7", "GET", undefined],
    ["/v1/shopping-lists", "POST", '{"days":7}'],
  ]);
});

test("HTTP errors use known fixed codes; forbidden preserves the snapshot but revokes updating", async () => {
  const prior = { status: "saved", days: 3, can_recalculate: true, shopping_list_id: "7" };
  for (const [status, code] of [
    [401, "UNAUTHORIZED"],
    [503, "AUTH_SERVICE_UNAVAILABLE"],
    [404, "ACCOUNT_NOT_INITIALIZED"],
    [409, "FAMILY_NOT_CONFIGURED"],
    [403, "PAID_FEATURE_REQUIRED"],
    [422, "VALIDATION_ERROR"],
    [500, "INTERNAL_SERVER_ERROR"],
  ]) {
    const api = loadApi(async () => {
      throw new ApiError(status, code);
    });
    const result = await domain.requestShoppingList(api, 3, "calculate", prior);
    assert.equal(result.error, code);
    assert.equal(result.result.shopping_list_id, prior.shopping_list_id);
    assert.equal(result.result.can_recalculate, status !== 403);
    assert.doesNotMatch(domain.shoppingErrorMessage(result.error), /private test string/);
  }
});

test("a response for the wrong days cannot replace a same-day saved result", async () => {
  const prior = { status: "saved", days: 3, can_recalculate: true };
  const api = loadApi(async () => ({ body: { status: "saved", days: 7 } }));
  const result = await domain.requestShoppingList(api, 3, "get", prior);
  assert.equal(result.result, prior);
  assert.equal(result.error, "INTERNAL_SERVER_ERROR");
});
