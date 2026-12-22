const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const test = require("node:test");
const { runInNewContext } = require("node:vm");
const ts = require("typescript");

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((ok, fail) => {
    resolve = ok;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function mount(signOut) {
  const source = readFileSync("app/items/LogoutButton.tsx", "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText;
  const auth = {};
  const destinations = [];
  const state = [];
  const refs = [];
  let stateCursor;
  let refCursor;
  const dialog = {
    open: false,
    showModal() {
      this.open = true;
    },
    close() {
      this.open = false;
    },
  };
  const jsx = (type, props) => ({ type, props });
  const modules = {
    "react/jsx-runtime": { jsx, jsxs: jsx },
    react: {
      useId: () => "logout-test",
      useRef(initial) {
        const index = refCursor++;
        return (refs[index] ??= { current: initial });
      },
      useState(initial) {
        const index = stateCursor++;
        if (!(index in state)) state[index] = initial;
        return [state[index], (value) => (state[index] = value)];
      },
    },
    "firebase/auth": {
      signOut: (instance) => {
        assert.equal(instance, auth);
        return signOut();
      },
    },
    "@/lib/firebase": { auth },
    "./logout.module.css": {},
  };
  const exports = {};
  runInNewContext(compiled, {
    exports,
    require(id) {
      assert.ok(id in modules, id);
      return modules[id];
    },
    window: { location: { replace: (path) => destinations.push(path) } },
  });
  function render() {
    stateCursor = refCursor = 0;
    const elements = [];
    function walk(node) {
      if (Array.isArray(node)) return node.forEach(walk);
      if (!node?.props) return;
      elements.push(node);
      walk(node.props.children);
    }
    walk(exports.LogoutButton());
    const modal = elements.find(({ type }) => type === "dialog").props;
    modal.ref.current = dialog;
    const buttons = elements.filter(({ type }) => type === "button").map(({ props }) => props);
    const description = elements.find(
      ({ type, props }) => type === "p" && props.id === modal["aria-describedby"],
    );
    return {
      modal,
      buttons,
      description: description?.props.children,
      alert: elements.find(({ props }) => props.role === "alert")?.props,
    };
  }
  return { render, dialog, destinations };
}

test("opening and cancelling the confirmation does not sign out or navigate", () => {
  const page = mount(() => assert.fail("signOut must not run"));
  const { buttons, description } = page.render();
  assert.equal(description, "もう一度見るにはログインが必要です。登録したストックは残ります。");
  assert.equal(buttons[1].autoFocus, true);
  buttons[0].onClick();
  assert.equal(page.dialog.open, true);
  buttons[1].onClick();
  assert.equal(page.dialog.open, false);
  assert.deepEqual(page.destinations, []);
});

test("confirmation waits for Firebase; repeat clicks and Escape during logout are blocked", async () => {
  const request = deferred();
  let calls = 0;
  const page = mount(() => {
    calls++;
    return request.promise;
  });
  const { buttons } = page.render();
  buttons[0].onClick();
  const pending = buttons[2].onClick();
  await buttons[2].onClick();
  const busy = page.render();
  let prevented = false;
  busy.modal.onCancel({ preventDefault: () => (prevented = true) });
  assert.equal(prevented, true);
  assert.deepEqual(
    busy.buttons.slice(1).map((button) => button.disabled),
    [true, true],
  );
  assert.equal(calls, 1);
  assert.deepEqual(page.destinations, []);
  request.resolve();
  await pending;
  assert.deepEqual(page.destinations, ["/login"]);
});

test("a sign-out failure is announced without navigating and can be retried", async () => {
  let attempts = 0;
  const page = mount(async () => {
    if (++attempts === 1) throw new Error("internal detail");
  });
  page.render().buttons[0].onClick();
  await page.render().buttons[2].onClick();
  const failed = page.render();
  assert.equal(page.dialog.open, true);
  assert.deepEqual(page.destinations, []);
  assert.match(failed.alert.children, /もう一度/);
  assert.doesNotMatch(failed.alert.children, /internal detail/);
  assert.equal(failed.buttons[2].disabled, false);
  await failed.buttons[2].onClick();
  assert.deepEqual(page.destinations, ["/login"]);
});
