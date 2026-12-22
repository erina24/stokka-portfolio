import assert from "node:assert/strict";
import test from "node:test";
import {
  groupTemplates,
  initialSelection,
  registerSelected,
  registrationFailure,
  toggleSelection,
  type StockTemplate,
} from "../lib/stock/recommended";

function item(
  id: string,
  group: string | null,
  isRecommended = false,
  quantityType: StockTemplate["quantity_type"] = "count",
): StockTemplate {
  return {
    template_id: id,
    name: id,
    stockpile_group_code: group,
    stockpile_group_name: group && `APIの${group}`,
    is_recommended: isRecommended,
    quantity_type: quantityType,
    category_major_code: "drinks",
    category_minor_code: "drinking_water",
    unit_code: quantityType === "count" ? "bottle" : null,
    content_amount: 500,
    content_unit: "ml",
  };
}

test("registers only selected templates, preserving source, expiry and quantity contracts", async () => {
  const count = { ...item("1", "water"), category_major_code: "other" };
  const bulk = {
    ...item("2", null, false, "bulk"),
    category_major_code: "other",
    category_minor_code: null,
  };
  const posts: unknown[] = [];
  await registerSelected(
    [count, bulk, item("3", null)],
    new Set(["1", "2"]),
    new Map(),
    async (data) => {
      posts.push(data);
    },
    registrationFailure,
  );
  const base = {
    input_method: "template",
    expires_on: null,
    expiry_precision: null,
    expiry_type: null,
    category_major_code: "other",
    content_amount: 500,
    content_unit: "ml",
    storage_location_code: null,
  };
  assert.deepEqual(posts, [
    {
      ...base,
      template_id: "1",
      name: "1",
      category_minor_code: "drinking_water",
      category_major_custom: null,
      quantity_type: "count",
      quantity: 0,
      unit_code: "bottle",
    },
    {
      ...base,
      template_id: "2",
      name: "2",
      category_minor_code: null,
      category_major_custom: "2",
      quantity_type: "bulk",
      remaining_level: "empty",
    },
  ]);
});

test("does not repeat saved or unknown products, but allows rejected and untouched products", async () => {
  const items = ["1", "2", "3", "4"].map((id) => item(id, null));
  const posted: string[] = [];
  const selected = new Set(items.map((template) => template.template_id));
  const first = await registerSelected(
    items,
    selected,
    new Map(),
    async ({ template_id }) => {
      posted.push(template_id);
      if (template_id === "2") throw 422;
      if (template_id === "3") throw new TypeError("network");
    },
    registrationFailure,
  );
  assert.deepEqual(posted, ["1", "2", "3"]);
  assert.equal(first.get("1"), "saved");
  assert.equal(first.get("2"), "invalid");
  assert.equal(first.get("3"), "unknown");
  assert.equal(first.has("4"), false);
  const second = await registerSelected(
    items,
    selected,
    first,
    async ({ template_id }) => {
      posted.push(template_id);
    },
    registrationFailure,
  );
  assert.deepEqual(posted, ["1", "2", "3", "2", "4"]);
  assert.equal(second.get("3"), "unknown");
});

test("empty selection sends nothing; a 401 stops before sending the next item", async () => {
  const items = [item("1", null), item("2", null)];
  let attempts = 0;
  const save = async () => {
    attempts++;
    throw 401;
  };
  await registerSelected(items, new Set(), new Map(), save, registrationFailure);
  assert.equal(attempts, 0);
  const result = await registerSelected(
    items,
    new Set(["1", "2"]),
    new Map(),
    save,
    registrationFailure,
  );
  assert.equal(attempts, 1);
  assert.equal(result.get("1"), "unauthorized");
  assert.equal(result.has("2"), false);
});

test("a template name exceeding the custom category limit is rejected without truncation", async () => {
  const template = {
    ...item("1", null),
    name: "あ".repeat(21),
    category_major_code: "other",
    category_minor_code: null,
  };
  const result = await registerSelected(
    [template],
    new Set(["1"]),
    new Map(),
    async () => assert.fail("an invalid name must never be posted"),
    registrationFailure,
  );
  assert.equal(result.get("1"), "invalid");
});

test("known groups follow the mock order, unknown groups remain, and ungrouped items come last", () => {
  const items = [
    item("1", null),
    item("2", "unknown"),
    item("10", "main_dish"),
    item("3", "water"),
    item("4", "ready_to_eat"),
    item("5", "side_dish"),
    item("6", "staple"),
    item("7", "unknown"),
    item("8", null),
  ];
  const groups = groupTemplates(items);
  assert.deepEqual(
    groups.map(({ code, name, items }) => [
      code,
      name,
      items.map(({ template_id }) => template_id),
    ]),
    [
      ["water", "APIのwater", ["3"]],
      ["staple", "APIのstaple", ["6"]],
      ["main_dish", "APIのmain_dish", ["10"]],
      ["side_dish", "APIのside_dish", ["5"]],
      ["ready_to_eat", "APIのready_to_eat", ["4"]],
      ["unknown", "APIのunknown", ["2", "7"]],
      [null, "そのほか", ["1", "8"]],
    ],
  );
  assert.deepEqual(groupTemplates([]), []);
  assert.equal(
    groupTemplates(Array.from({ length: 105 }, (_, id) => item(String(id), null)))[0].items.length,
    105,
  );
});

test("initial selection uses flags and toggles preserve string IDs and management types", () => {
  const longId = "9223372036854775807";
  const items = [item(longId, null, true, "bulk"), item("2", "water")];
  const initial = initialSelection(items);
  const changed = toggleSelection(toggleSelection(initial, longId), "2");
  assert.deepEqual([...initial], [longId]);
  assert.deepEqual([...changed], ["2"]);
  assert.equal(groupTemplates(items)[1].items[0].quantity_type, "bulk");
});
