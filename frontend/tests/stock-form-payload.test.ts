import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import test from "node:test";
import { runInNewContext } from "node:vm";
import * as expiry from "../lib/stock/expiry";
import * as stockForm from "../lib/stock/form";
import * as options from "../lib/stock/options";
import * as stockTags from "../lib/stock/tags";
import * as stockEdit from "../lib/stock/edit";
import * as stockTemplates from "../lib/stock/templates";
import type { Stock, StockCreate, StockPatch } from "../lib/stock/types";
import * as stockFormPayload from "../lib/stocks/stock-form-payload";
import {
  mapStockFormErrors,
  toStockCreateRequestFromForm,
  type StockFormPayloadValues,
} from "../lib/stocks/stock-form-payload";
import {
  toStockCreateRequest,
  type StockRegistrationFormValues,
} from "../lib/stocks/to-stock-create-request";

function form(changes: Partial<StockRegistrationFormValues> = {}): StockRegistrationFormValues {
  return {
    name: "テストの魚缶",
    category_major_code: "fish",
    category_major_custom: "",
    category_minor_code: "canned_fish",
    quantity_type: "count",
    quantity: "1",
    unit_code: "can",
    expires_on: "2027-02",
    expiry_precision: "month",
    expiry_type: "best_before",
    remaining_level: "",
    storage_location_code: "",
    ...changes,
  };
}

function payloadForm(changes: Partial<StockFormPayloadValues> = {}): StockFormPayloadValues {
  return {
    ...stockForm.EMPTY_FORM,
    ...form(),
    month_only: false,
    expires_on: "2027-03-14",
    expires_month: "1999-01",
    ...changes,
  };
}

function payload(changes: Partial<StockRegistrationFormValues> = {}) {
  const result = toStockCreateRequest(form(changes));
  assert.equal(result.ok, true, JSON.stringify(result));
  if (!result.ok) throw new Error("Expected valid form");
  return result.payload;
}

function invalid(
  changes: Partial<StockRegistrationFormValues>,
  field: keyof StockRegistrationFormValues,
) {
  const result = toStockCreateRequest(form(changes));
  assert.equal(result.ok, false, JSON.stringify(changes));
  if (result.ok) throw new Error("Expected field error");
  assert.ok(result.errors[field], JSON.stringify(result.errors));
  assert.equal("payload" in result, false);
  return result.errors;
}

test("count form becomes the stock creation request with explicit nullable fields", () => {
  assert.deepEqual(payload(), {
    name: "テストの魚缶",
    category_major_code: "fish",
    category_major_custom: null,
    category_minor_code: "canned_fish",
    quantity_type: "count",
    quantity: 1,
    unit_code: "can",
    expires_on: "2027-02-28",
    expiry_precision: "month",
    expiry_type: "best_before",
    storage_location_code: null,
    content_amount: null,
    content_unit: null,
  });
});

test("month precision respects Gregorian leap years and year boundaries", () => {
  for (const [input, expected] of [
    ["2024-02", "2024-02-29"],
    ["2000-02", "2000-02-29"],
    ["2100-02", "2100-02-28"],
    ["2027-04", "2027-04-30"],
    ["2027-12", "2027-12-31"],
    ["0001-02", "0001-02-28"],
  ])
    assert.equal(payload({ expires_on: input }).expires_on, expected);
});

test("valid day and past dates are preserved without timezone conversion", () => {
  for (const value of ["2024-02-29", "2000-01-02", "2027-12-31"]) {
    assert.equal(payload({ expires_on: value, expiry_precision: "day" }).expires_on, value);
  }
});

test("invalid or mismatched dates never produce a request", () => {
  for (const value of ["", "2027-00", "2027-13", "0000-01", "2027-2", "2027-02-28"]) {
    invalid({ expires_on: value }, "expires_on");
  }
  for (const value of [
    "2027-02-29",
    "2100-02-29",
    "2027-04-31",
    "2027-01-00",
    "2027-02",
    "2027-1-01",
  ]) {
    invalid({ expires_on: value, expiry_precision: "day" }, "expires_on");
  }
  invalid({ expiry_precision: "" }, "expiry_precision");
});

test("zero quantity is valid; missing quantity must not turn into zero", () => {
  for (const value of ["0", "999"])
    assert.equal(payload({ quantity: value }).quantity, Number(value));
  for (const value of ["", " ", "-1", "1000", "1.5", "1e2", "NaN", "Infinity"])
    invalid({ quantity: value }, "quantity");
  invalid({ unit_code: "" }, "unit_code");
});

test("inactive fields are omitted even when old hidden form values remain", () => {
  assert.equal("remaining_level" in payload({ remaining_level: "half" }), false);
  for (const level of ["full", "half", "low"]) {
    const result = payload({
      quantity_type: "bulk",
      remaining_level: level,
      quantity: "old",
      unit_code: "old",
    });
    assert.equal(result.remaining_level, level);
    assert.equal("quantity" in result, false);
    assert.equal("unit_code" in result, false);
  }
  invalid({ quantity_type: "bulk", remaining_level: "" }, "remaining_level");
  invalid({ quantity_type: "bulk", remaining_level: "empty" }, "remaining_level");
  invalid({ quantity_type: "" }, "quantity_type");
});

test("other category requires a nonblank custom name; known categories discard stale custom values", () => {
  assert.equal(payload({ category_major_custom: "old hidden name" }).category_major_custom, null);
  assert.equal(
    payload({
      category_major_code: "other",
      category_major_custom: " 非常食セット ",
    }).category_major_custom,
    " 非常食セット ",
  );
  for (const custom of ["", " ", "あ".repeat(21)]) {
    const errors = invalid(
      { category_major_code: "other", category_major_custom: custom },
      "category_major_custom",
    );
    assert.equal(errors.category_major_custom, "分類名を1〜20文字で入れてください");
  }
  assert.equal(
    invalid({ category_major_code: "" }, "category_major_code").category_major_code,
    "食材分類を選んでください",
  );
});

test("optional blank fields become null, with no hardcoded master list", () => {
  const result = payload({
    category_minor_code: "",
    storage_location_code: "",
    expiry_type: "",
  });
  assert.equal(result.category_minor_code, null);
  assert.equal(result.storage_location_code, null);
  assert.equal(result.expiry_type, null);
  const future = payload({
    category_major_code: "future_major",
    category_minor_code: "future_minor",
    unit_code: "future_unit",
  });
  assert.equal(future.category_major_code, "future_major");
  assert.equal(future.category_minor_code, "future_minor");
  invalid({ expiry_type: "manufactured" }, "expiry_type");
});

test("name and custom text are not mutated or silently trimmed", () => {
  const values = Object.freeze(form({ name: " テストの魚缶 " }));
  const before = JSON.stringify(values);
  const result = toStockCreateRequest(values);
  assert.equal(result.ok, true);
  if (result.ok) assert.equal(result.payload.name, " テストの魚缶 ");
  assert.equal(JSON.stringify(values), before);
  for (const name of ["", " ", "あ".repeat(51)]) invalid({ name }, "name");
});

test("optional content amount and unit are validated as a pair without rounding", () => {
  assert.equal(payload({ content_amount: "70", content_unit: "g" }).content_amount, 70);
  assert.equal(payload({ content_amount: "0.01", content_unit: "ml" }).content_amount, 0.01);
  assert.equal(
    payload({ content_amount: "999999.99", content_unit: "g" }).content_amount,
    999999.99,
  );
  const rangeError = "内容量は0より大きく999999.99以下、小数2桁までで入力してください";
  const pairError = "内容量は数と単位(g・mL)をセットで入れてください";
  for (const value of ["0", "-1", "1000000", "1.234", "1e3", "NaN", "Infinity"]) {
    for (const unit of ["g", ""]) {
      const errors = invalid({ content_amount: value, content_unit: unit }, "content_amount");
      assert.equal(mapStockFormErrors(errors).content_amount, rangeError);
    }
  }
  const noUnit = invalid({ content_amount: "70", content_unit: "" }, "content_unit");
  assert.equal(mapStockFormErrors(noUnit).content_amount, pairError);
  for (const amount of ["", " "]) {
    const noAmount = invalid({ content_amount: amount, content_unit: "g" }, "content_amount");
    assert.equal(mapStockFormErrors(noAmount).content_amount, pairError);
  }
  const unsupportedUnit = invalid({ content_amount: "70", content_unit: "kg" }, "content_unit");
  assert.equal(
    mapStockFormErrors(unsupportedUnit).content_amount,
    "内容量の単位を選択してください",
  );
});

test("unresolved review fields prevent request creation until the caller confirms them", () => {
  const result = toStockCreateRequest(form(), ["expires_on"]);
  assert.equal(result.ok, false);
  if (!result.ok) assert.ok(result.errors.expires_on);
  assert.equal("payload" in result, false);
  assert.equal(toStockCreateRequest(form(), []).ok, true);
});

test("month-only form forwards expires_month and ignores a stale day value", () => {
  const result = toStockCreateRequestFromForm(
    payloadForm({
      month_only: true,
      expires_month: "2027-04",
      expires_on: "1999-01-02",
    }),
  );

  assert.equal(result.ok, true);
  if (result.ok) {
    assert.equal(result.payload.expires_on, "2027-04-30");
    assert.equal(result.payload.expiry_precision, "month");
  }
});

test("day-precision form forwards expires_on and ignores a stale month value", () => {
  const result = toStockCreateRequestFromForm(
    payloadForm({
      month_only: false,
      expires_on: "2027-03-14",
      expires_month: "1999-01",
    }),
  );

  assert.equal(result.ok, true);
  if (result.ok) {
    assert.equal(result.payload.expires_on, "2027-03-14");
    assert.equal(result.payload.expiry_precision, "day");
  }
});

test("form error mapping combines expiry fields and sends content unit errors to amount", () => {
  assert.deepEqual(
    mapStockFormErrors({
      expires_on: "日付が必要です",
      expiry_precision: "精度を選択してください",
      content_unit: "単位を選んでください",
      quantity: "個数を確認してください",
    }),
    {
      expiry: "日付が必要です",
      content_amount: "単位を選んでください",
      quantity: "個数を確認してください",
    },
  );
});

test("unconfirmed selected month remains an error in the expiry field", () => {
  const result = toStockCreateRequestFromForm(
    payloadForm({
      month_only: true,
      expires_month: "2027-04",
    }),
    ["expires_month"],
  );

  assert.equal(result.ok, false);
  if (!result.ok) {
    assert.equal(mapStockFormErrors(result.errors).expiry, "読み取り候補を確認してください");
    assert.equal("payload" in result, false);
  }
});

test("unconfirmed API expiry precision is passed through to the shared converter", () => {
  const result = toStockCreateRequestFromForm(
    payloadForm({
      month_only: true,
      expires_month: "2027-04",
    }),
    ["expiry_precision"],
  );

  assert.equal(result.ok, false);
  if (!result.ok) {
    assert.equal(mapStockFormErrors(result.errors).expiry, "読み取り候補を確認してください");
  }
});

test("client household ids, AI metadata and photos never enter the request", () => {
  const values = {
    ...form(),
    household_id: "untrusted",
    review_fields: ["quantity"],
    front_image: "image-data",
    input_method: "photo",
    template_id: "123",
  };
  const result = toStockCreateRequest(values);
  assert.equal(result.ok, true);
  if (result.ok)
    for (const field of [
      "household_id",
      "review_fields",
      "front_image",
      "input_method",
      "template_id",
    ]) {
      assert.equal(field in result.payload, false);
    }
});

test("estimated keeps the input date and unsupported expiry types fail", () => {
  const estimated = payload({
    expiry_precision: "day",
    expires_on: "2027-03-14",
    expiry_type: "estimated",
  });
  assert.equal(estimated.expiry_type, "estimated");
  assert.equal(estimated.expires_on, "2027-03-14");
  const invalid = toStockCreateRequest(form({ expiry_type: "unknown" }));
  assert.equal(invalid.ok, false);
  if (!invalid.ok) assert.ok(invalid.errors.expiry_type);
});

test("screen boundary trims before counting API characters while the converter preserves input", () => {
  const name = "🍙".repeat(50);
  const custom = "🥫".repeat(20);
  const values = payloadForm({
    name: `  ${name}  `,
    category_major_code: "other",
    category_major_custom: ` ${custom} `,
  });
  const result = toStockCreateRequestFromForm(values);
  assert.ok(result.ok);
  assert.equal(result.payload.name, name);
  assert.equal(result.payload.category_major_custom, custom);
  assert.equal(toStockCreateRequestFromForm({ ...values, name: name + "a" }).ok, false);
  assert.equal(
    toStockCreateRequestFromForm({ ...values, category_major_custom: custom + "a" }).ok,
    false,
  );
  assert.equal(toStockCreateRequest(form({ name: values.name })).ok, false);
});

type Element = {
  type: unknown;
  props: {
    children?: unknown;
    id?: string;
    name?: string;
    value?: string;
    disabled?: boolean;
    variant?: "primary" | "secondary";
    onSubmit?: (event: { preventDefault(): void }) => void;
    onClick?: () => void;
    onChange?: () => void;
    "aria-invalid"?: "true";
    "aria-label"?: string;
  };
};

function findElement(tree: unknown, match: (element: Element) => boolean): Element | undefined {
  if (Array.isArray(tree)) {
    for (const child of tree) {
      const found = findElement(child, match);
      if (found) return found;
    }
  } else if (tree && typeof tree === "object" && "props" in tree) {
    const element = tree as Element;
    return match(element) ? element : findElement(element.props.children, match);
  }
}

// 写真読み取りの統合などで page.tsx を変更するときは、実行時 import に対応する
// modules のスタブ、useState の初期状態（先頭のフォーム値と呼び出し順）、
// 期限切れ確認ボタンの文言「登録する」で探す箇所を見直す。
function renderStockPage(
  values: StockFormPayloadValues,
  scan?: (photos: FormData) => Promise<unknown>,
  editing?: Stock,
  templateId?: string,
  onboardingRegistered?: boolean,
  apiManual = false,
) {
  const ts: typeof import("typescript") = createRequire(resolve("package.json"))("typescript");
  const source = readFileSync("app/items/new/page.tsx", "utf8");
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const state: unknown[] = [];
  if (editing) state[0] = { status: "ready", stock: editing };
  state[3] = values;
  if (scan || apiManual) state[5] = { status: "ready", options: options.FALLBACK_OPTIONS };
  if (templateId) state[12] = templateId;
  let photos = new FormData();
  if (scan) photos.set("front_image", new File(["synthetic"], "test.jpg"));
  const refs: { current: unknown }[] = [];
  let refCursor = 0;
  const sent: StockCreate[] = [];
  const patched: StockPatch[] = [];
  const converted: ReturnType<typeof toStockCreateRequestFromForm>[] = [];
  let cursor = 0;
  const jsx = (type: unknown, props: Element["props"]): Element => ({ type, props });
  const modules: Record<string, unknown> = {
    "react/jsx-runtime": { jsx, jsxs: jsx },
    react: {
      useState: (initial: unknown) => {
        const index = cursor++;
        if (!(index in state)) state[index] = initial;
        return [
          state[index],
          (value: unknown) => {
            state[index] = typeof value === "function" ? value(state[index]) : value;
          },
        ];
      },
      useCallback: (fn: unknown) => fn,
      useEffect: () => {},
      useRef: (current: unknown) => (refs[refCursor++] ??= { current }),
    },
    "next/link": () => null,
    "next/navigation": {
      useRouter: () => ({ push() {} }),
      usePathname: () =>
        editing ? `/items/${editing.id}` : scan ? "/items/new/photo" : "/items/new",
    },
    "@/components/onboarding/drafts": {
      readFoodDraft: () => undefined,
      saveFoodDraft: () => {},
      clearDraft: () => {},
    },
    "@/components/onboarding/useOnboarding": {
      useOnboarding: () => ({
        progress: onboardingRegistered === undefined ? null : { registered: onboardingRegistered },
      }),
    },
    "@/components/onboarding/OnboardingProgress": { OnboardingProgress: () => null },
    "@/lib/stockScan": {
      scanStockPhotos: scan,
      scanErrorMessage: () => "通信に失敗しました",
    },
    "@/lib/stock/api": {
      STOCK_API_MODE: scan || apiManual ? "api" : "mock",
      stockApi: {
        createStock: async (request: StockCreate) => {
          sent.push(request);
        },
        updateStock: async (_id: string, request: StockPatch) => {
          patched.push(request);
        },
      },
    },
    "@/lib/stock/form": stockForm,
    "@/lib/stock/expiry": expiry,
    "@/lib/stock/options": options,
    "@/lib/stocks/stock-form-payload": {
      ...stockFormPayload,
      toStockCreateRequestFromForm: (...args: Parameters<typeof toStockCreateRequestFromForm>) => {
        const result = toStockCreateRequestFromForm(...args);
        converted.push(result);
        return result;
      },
    },
    "../Icon": {},
    // 用途タグ(#134)。入力欄はこのテストでは出さない(タグなし = いままでと同じ中身を送る)
    "@/lib/stock/tags": stockTags,
    "@/lib/stock/edit": stockEdit,
    "@/lib/stock/templates": stockTemplates,
    "@/lib/stock/templates-api": {},
    "./TagField": { TagField: () => null },
    "./photo/PhotoPicker": { PhotoPicker: "PhotoPicker" },
    "./photo/registration.module.css": { default: {} },
    "@/components/shared-ui/shared-ui.module.css": { default: {} },
    "@/components/shared-ui/primitives": {
      Button: "button",
      Card: "div",
      TextField: "input",
      LoadingStatus: "div",
    },
  };
  const exports: { default?: () => unknown } = {};
  runInNewContext(output, {
    exports,
    File,
    FormData: function () {
      return photos;
    },
    require(id: string) {
      assert.ok(id in modules, id);
      return modules[id];
    },
  });
  const render = () => {
    cursor = refCursor = 0;
    return exports.default!();
  };
  return {
    render,
    sent,
    patched,
    converted,
    replaceInput: (next: StockFormPayloadValues) => {
      state[3] = next;
    },
    scan: () =>
      findElement(render(), (node) => node.type === "form" && node.props.id === "photo-scan")!.props
        .onSubmit!({ preventDefault() {} }),
    choosePhotos: (front: File, back: File) => {
      photos = new FormData();
      photos.set("front_image", front);
      photos.set("back_image", back);
      findElement(render(), (node) => node.props.id === "photo-scan")!.props.onChange!();
    },
    press: (label: string) =>
      findElement(
        render(),
        (node) =>
          node.type === "button" &&
          (node.props.children === label || node.props["aria-label"] === label) &&
          node.props.onClick !== undefined,
      )!.props.onClick!(),
    submit: () =>
      findElement(render(), (node) => node.type === "form" && node.props.id !== "photo-scan")!.props
        .onSubmit!({
        preventDefault() {},
      }),
  };
}

test("screen shows converter errors and does not call the stock API", () => {
  const page = renderStockPage(payloadForm({ quantity: "", content_amount: "12.345" }));
  page.submit();
  assert.equal(page.converted.length, 1);
  assert.equal(page.converted[0].ok, false);
  assert.ok(findElement(page.render(), (node) => node.props["aria-invalid"] === "true"));
  assert.equal(page.sent.length, 0);
});

test("screen sends the exact approved expired payload, even if the inputs change", () => {
  const page = renderStockPage(
    payloadForm({
      name: " 米 ",
      month_only: true,
      expires_month: "2020-02",
      expires_on: "2099-11-03",
      expiry_type: "estimated",
    }),
  );
  page.submit();
  const [approved] = page.converted;
  assert.ok(approved?.ok);
  assert.equal(approved.payload.expires_on, "2020-02-29");
  assert.equal(approved.payload.name, "米");
  assert.equal(approved.payload.expiry_type, "estimated");
  assert.equal(page.sent.length, 0);
  page.replaceInput(payloadForm({ name: "別の品" }));
  const confirm = findElement(page.render(), (node) => node.props.children === "登録する");
  assert.ok(confirm?.props.onClick);
  confirm.props.onClick();
  assert.equal(page.converted.length, 1);
  assert.equal(page.sent.length, 1);
  assert.equal(page.sent[0], approved.payload);
});

const photoCandidate = {
  status: "needs_review",
  message: "読み取り候補",
  candidate: {
    name: "試験の備蓄",
    category_major_code: "staple",
    category_major_custom: null,
    category_minor_code: null,
    quantity_type: "count",
    quantity: 2,
    unit_code: "bag",
    expires_on: "2099-02",
    expiry_precision: "month",
    expiry_type: null,
  },
  review_fields: ["expiry_type"],
};

test("photo form blocks save while reading and until the candidate is confirmed", async () => {
  let finish!: (value: unknown) => void;
  const page = renderStockPage(
    payloadForm(),
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const pending = page.scan();
  page.submit();
  assert.equal(page.sent.length, 0);
  finish({
    ...photoCandidate,
    candidate: {
      ...photoCandidate.candidate,
      name: "誤読された野菜エキス",
      category_major_code: "vegetable",
    },
  });
  await pending;
  const reviewHelp = findElement(page.render(), (node) => node.props.id === "photo-review-help");
  assert.match([reviewHelp?.props.children].flat().join(""), /「要確認」以外も含め/);
  page.submit();
  assert.equal(page.sent.length, 0);
  page.press("すべての項目を確認した");
  page.submit();
  page.submit();
  assert.equal(page.sent.length, 0);
  page.press("保存する");
  assert.equal(page.sent.length, 1);
  const discard = findElement(
    page.render(),
    (node) => node.props.children === "候補を破棄して手入力",
  );
  assert.equal(discard?.props.disabled, true);
  discard?.props.onClick?.();
  assert.ok(findElement(page.render(), (node) => node.props.id === "photo-review-form"));
  assert.equal((page.sent[0] as StockCreate & { input_method?: string }).input_method, "photo");
  assert.equal(page.sent[0].expires_on, "2099-02-28");
  assert.equal(page.sent[0].expiry_type, null);
  assert.equal((page.sent[0] as StockCreate & { template_id?: string | null }).template_id, null);
});

test("discarding a photo candidate restores the original draft without sending another request", async () => {
  const label = "候補を破棄して手入力";
  const original = payloadForm({ name: "手入力の備蓄" });
  let scans = 0;
  let finish!: (value: unknown) => void;
  const page = renderStockPage(original, () => {
    scans++;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  const action = () => findElement(page.render(), (node) => node.props.children === label);
  const pending = page.scan();
  assert.equal(action(), undefined);
  finish(photoCandidate);
  await pending;
  assert.equal(
    findElement(page.render(), (node) => node.props.id === "name")?.props.value,
    "試験の備蓄",
  );
  assert.equal(action()?.props.disabled, false);
  const review = findElement(page.render(), (node) => node.props.id === "photo-review-form");
  assert.equal(findElement(review, (node) => node.props.children === label)?.props.disabled, false);
  page.press("すべての項目を確認した");
  page.submit();
  assert.equal(action()?.props.disabled, true);
  page.press("戻る");
  page.press(label);
  const manual = page.render();
  assert.equal(
    findElement(manual, (node) => node.props.id === "photo-stage-title")?.props.children,
    "ストックを登録",
  );
  assert.equal(findElement(manual, (node) => node.props.id === "name")?.props.value, original.name);
  assert.equal(
    findElement(manual, (node) => node.props.id === "photo-scan"),
    undefined,
  );
  assert.equal(
    findElement(manual, (node) => node.props.id === "photo-review-help"),
    undefined,
  );
  assert.equal(
    findElement(manual, (node) => node.props.id === "expiry_type-review"),
    undefined,
  );
  assert.equal(scans, 1);
  assert.equal(page.sent.length, 0);
  page.submit();
  assert.equal(page.converted.at(-1)?.ok, true);
  page.press("戻る");
  assert.equal(page.sent.length, 0);
  page.submit();
  page.press("保存する");
  assert.equal(page.sent.length, 1);
  assert.equal(page.sent[0].name, original.name);
  assert.equal(
    (page.sent[0] as StockCreate & { input_method?: string }).input_method ?? "manual",
    "manual",
  );
});

test("failed or unreadable rescans invalidate prior candidates and allow explicit manual fallback", async () => {
  let attempt = 0;
  const page = renderStockPage(payloadForm(), async () => {
    attempt++;
    if (attempt === 2) throw new Error("upstream failure");
    if (attempt === 3)
      return {
        status: "unreadable",
        candidate: null,
        review_fields: [],
        message: "手入力してください",
      };
    return photoCandidate;
  });
  await page.scan();
  page.press("すべての項目を確認した");
  await page.scan();
  page.submit();
  assert.equal(page.sent.length, 0);
  assert.ok(findElement(page.render(), (node) => node.props.children === "通信に失敗しました"));
  await page.scan();
  page.submit();
  assert.equal(page.sent.length, 0);
  assert.ok(findElement(page.render(), (node) => node.props.children === "手入力してください"));
  page.press("手入力する");
  page.submit();
  assert.equal(page.sent.length, 0);
  page.press("保存する");
  assert.equal(page.sent.length, 1);
  assert.equal(
    (page.sent[0] as StockCreate & { input_method?: string }).input_method ?? "manual",
    "manual",
  );
});

test("photo converter accepts undated empty stock without guessing a date or expiry type", () => {
  for (const mode of [
    { quantity_type: "count", quantity: "0" },
    { quantity_type: "bulk", remaining_level: "empty" },
  ]) {
    const result = toStockCreateRequestFromForm(
      payloadForm({ ...mode, expires_on: "", expires_month: "", expiry_type: "best_before" }),
      [],
      "photo",
    );
    assert.ok(result.ok);
    assert.deepEqual(
      [result.payload.expires_on, result.payload.expiry_precision, result.payload.expiry_type],
      [null, null, null],
    );
  }
});

test("photo candidate does not fill a custom category from a template name or a stale code", () => {
  const mapped = stockForm.formWithPhotoCandidate(
    stockForm.EMPTY_FORM,
    {
      ...photoCandidate.candidate,
      category_major_code: "other",
      category_minor_code: "existing_other",
      category_major_custom: "AIの自由分類名",
      unit_code: "unknown-unit",
      quantity_type: "count",
      expiry_precision: "month",
    },
    {
      ...options.FALLBACK_OPTIONS,
      minor_categories: [{ code: "existing_other", label: "既定分類", major_code: "other" }],
    },
  );
  assert.equal(mapped.category_minor_code, "existing_other");
  assert.equal(mapped.category_major_custom, "");
  assert.equal(mapped.unit_code, "");
  const result = toStockCreateRequestFromForm({ ...mapped, unit_code: "bag" }, [], "photo");
  assert.ok(result.ok);
  assert.equal(result.payload.category_major_custom, null);
});

test("bulk registration omits empty, explains a carried empty value, and saves full without relabeling its code", () => {
  const values = payloadForm({ quantity_type: "bulk", remaining_level: "empty" });
  const page = renderStockPage(values, undefined, undefined, "901");
  const field = (value: string) =>
    findElement(
      page.render(),
      ({ props }) => props.name === "remaining_level" && props.value === value,
    );
  assert.equal(field("empty"), undefined);
  assert.ok(
    findElement(
      page.render(),
      ({ props }) => props.children === "新規登録では、残量を選び直してください。",
    ),
  );
  page.submit();
  assert.equal(page.converted.length, 0);
  assert.equal(options.REMAINING_LABELS.full, "未開封・たっぷり");
  assert.ok(
    findElement(
      page.render(),
      ({ type, props }) =>
        type === "label" &&
        Array.isArray(props.children) &&
        props.children.includes("未開封・たっぷり") &&
        props.children.some(
          (child) => child?.props?.name === "remaining_level" && child.props.value === "full",
        ),
    ),
  );
  page.replaceInput({ ...values, remaining_level: "full" });
  page.submit();
  page.press("戻る");
  assert.equal(page.sent.length, 0);
  page.submit();
  const confirm = findElement(
    page.render(),
    (node) => node.props.children === "保存する" && node.props.onClick !== undefined,
  )!;
  confirm.props.onClick!();
  confirm.props.onClick!();
  assert.equal(page.sent.length, 1);
  assert.equal(page.sent[0].quantity_type === "bulk" && page.sent[0].remaining_level, "full");
  assert.equal(page.sent[0].template_id, "901");
});

test("editing keeps the empty option and supports saving it without an expiry", () => {
  const values = payloadForm({
    quantity_type: "bulk",
    remaining_level: "empty",
    expires_on: "",
    expires_month: "",
  });
  const page = renderStockPage(values, undefined, {
    id: "3",
    version: 1,
    tags: [],
  } as unknown as Stock);
  assert.ok(
    findElement(
      page.render(),
      ({ props }) => props.name === "remaining_level" && props.value === "empty",
    ),
  );
  page.submit();
  page.press("戻る");
  assert.equal(page.patched.length, 0);
  page.submit();
  page.press("保存する");
  assert.equal(page.patched.length, 1);
  assert.equal(
    page.patched[0].quantity_type === "bulk" && page.patched[0].remaining_level,
    "empty",
  );
  assert.deepEqual(
    [page.patched[0].expires_on, page.patched[0].expiry_precision, page.patched[0].expiry_type],
    [null, null, null],
  );
});

test("replacing a photo clears confirmation and a rescan sends only the selected image files", async () => {
  const keys: string[][] = [];
  const page = renderStockPage(payloadForm(), async (photos) => {
    keys.push([...photos.keys()]);
    return {
      ...photoCandidate,
      candidate: { ...photoCandidate.candidate, quantity_type: "bulk", quantity: null },
    };
  });
  const front = new File(["front"], "front.jpg", { type: "image/jpeg" });
  const back = new File(["back"], "back.jpg", { type: "image/jpeg" });
  page.choosePhotos(front, new File([], ""));
  await page.scan();
  assert.equal(
    findElement(
      page.render(),
      ({ props }) => props.name === "remaining_level" && props.value === "empty",
    ),
    undefined,
  );
  page.press("すべての項目を確認した");
  page.choosePhotos(front, back);
  assert.equal(
    findElement(page.render(), ({ props }) => props.children === "すべての項目を確認済み"),
    undefined,
  );
  page.submit();
  assert.equal(page.converted.length, 0);
  await page.scan();
  page.submit();
  assert.equal(page.converted.length, 0);
  assert.deepEqual(keys, [["front_image"], ["front_image", "back_image"]]);
});

test("onboarding promotes the next action only after food registration", () => {
  for (const registered of [false, true]) {
    const page = renderStockPage(payloadForm(), undefined, undefined, undefined, registered);
    const label = registered ? "レシピへ進む" : "あとで登録する";
    const action = findElement(page.render(), (node) => node.props.children === label);
    assert.equal(action?.props.variant, registered ? "primary" : "secondary");
  }
});

test("shared registration form uses the agreed photo and classification labels", () => {
  const tree = renderStockPage(
    payloadForm(),
    undefined,
    undefined,
    undefined,
    undefined,
    true,
  ).render();
  assert.ok(
    findElement(
      tree,
      ({ props }) =>
        Array.isArray(props.children) &&
        props.children.some((child) => typeof child === "string" && child.trim() === "写真で登録"),
    ),
  );
  assert.ok(
    findElement(
      tree,
      ({ type, props }) =>
        type === "label" &&
        !!findElement(
          props.children,
          ({ props: child }) =>
            Array.isArray(child.children) && child.children.includes("食材の分類"),
        ),
    ),
  );
});
