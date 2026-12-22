const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const test = require("node:test");
const { runInNewContext } = require("node:vm");
const ts = require("typescript");

test("signup keeps the registered-email error associated with the email field", async () => {
  const values = [
    { email: "test@example.invalid", password: "synthetic", passwordConfirm: "synthetic" },
  ];
  let cursor = 0;
  let calls = 0;
  const jsx = (type, props) => ({ type, props });
  class FirebaseError extends Error {
    code = "auth/email-already-in-use";
  }
  const exports = {};
  const source = readFileSync("app/signup/page.tsx", "utf8");
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  runInNewContext(output, {
    exports,
    require(id) {
      if (id === "react/jsx-runtime") return { jsx, jsxs: jsx };
      if (id === "react")
        return {
          useState(initial) {
            const i = cursor++;
            if (!(i in values)) values[i] = initial;
            return [
              values[i],
              (value) => {
                values[i] = value;
              },
            ];
          },
        };
      if (id === "next/navigation")
        return { useRouter: () => ({ push: () => assert.fail("unexpected navigation") }) };
      if (id === "firebase/app") return { FirebaseError };
      if (id === "firebase/auth")
        return {
          createUserWithEmailAndPassword: async () => {
            calls++;
            throw new FirebaseError();
          },
        };
      if (id.endsWith("/authSchemas"))
        return { signupSchema: { safeParse: (data) => ({ success: true, data }) } };
      return { default: "Link", AuthScreen: "AuthScreen", EyeIcon: "EyeIcon" };
    },
  });
  function render() {
    cursor = 0;
    const elements = [];
    function walk(node) {
      if (Array.isArray(node)) return node.forEach(walk);
      if (!node?.props) return;
      elements.push(node);
      walk(node.props.children);
    }
    walk(exports.default());
    return elements;
  }
  await render()
    .find(({ type }) => type === "form")
    .props.onSubmit({ preventDefault() {} });
  const result = render();
  const email = result.find(({ props }) => props.id === "signup-email").props;
  const error = result.find(({ props }) => props.role === "alert").props;
  assert.equal(calls, 1);
  assert.equal(email["aria-invalid"], true);
  assert.equal(error.children, "このメールアドレスは登録済みです");
  assert.ok(error.id);
  assert.equal(email["aria-describedby"], error.id);
});
