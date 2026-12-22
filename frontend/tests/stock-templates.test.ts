import assert from "node:assert/strict";
import { test } from "node:test";
import { EMPTY_FORM } from "../lib/stock/form";
import type { StockTemplate } from "../lib/stock/recommended";
import {
  MOCK_TEMPLATES,
  templateHref,
  templateSubLabel,
  templateToForm,
  withTemplate,
} from "../lib/stock/templates";
import type { StockCreate } from "../lib/stock/types";

const saba = MOCK_TEMPLATES[0];

const rice: StockTemplate = {
  template_id: "12",
  name: "お米",
  quantity_type: "bulk",
  category_major_code: "staple",
  category_minor_code: "rice",
  unit_code: null,
  content_amount: 2000,
  content_unit: "g",
  is_recommended: true,
  stockpile_group_code: "staple",
  stockpile_group_name: "主食",
};

test("登録画面への URL は template に ID を入れる", () => {
  assert.equal(templateHref("901"), "/items/new?template=901");
  assert.equal(templateHref("a b"), "/items/new?template=a%20b");
});

test("2行目は小分類の名前。小分類がなければ大分類の名前", () => {
  assert.equal(templateSubLabel(saba), "魚の缶詰(水煮)");
  assert.equal(templateSubLabel({ ...saba, category_minor_code: null }), "魚");
});

test("数で管理のひな形は 名前・分類・単位 が入り、数量と期限は空のまま", () => {
  const form = templateToForm(saba);
  assert.equal(form.name, "サバ水煮缶");
  assert.equal(form.category_major_code, "fish");
  assert.equal(form.category_minor_code, "canned_fish_in_water");
  assert.equal(form.quantity_type, "count");
  assert.equal(form.unit_code, "can");
  assert.equal(form.quantity, EMPTY_FORM.quantity);
  assert.equal(form.expires_on, "");
  assert.equal(form.expires_month, "");
  assert.equal(form.storage_location_code, "");
});

test("大袋のひな形は 単位を入れず、内容量を文字で入れる", () => {
  const form = templateToForm(rice);
  assert.equal(form.quantity_type, "bulk");
  assert.equal(form.unit_code, "");
  assert.equal(form.content_amount, "2000");
  assert.equal(form.content_unit, "g");
});

test("その他(小分類なし)のひな形は 分類名に名前を入れる", () => {
  const form = templateToForm({ ...saba, category_major_code: "other", category_minor_code: null });
  assert.equal(form.category_major_custom, "サバ水煮缶");
  assert.equal(form.category_minor_code, "");
});

test("保存の中身に input_method と template_id(文字列)をつける", () => {
  const payload: StockCreate = {
    name: "サバ水煮缶",
    quantity_type: "count",
    quantity: 2,
    unit_code: "can",
    content_amount: null,
    content_unit: null,
    expires_on: "2028-05-01",
    expiry_precision: "month",
    expiry_type: "best_before",
    category_major_code: "fish",
    category_major_custom: null,
    category_minor_code: "canned_fish_in_water",
    storage_location_code: null,
  };
  const sent = withTemplate(payload, "901");
  assert.equal(sent.input_method, "template");
  assert.equal(sent.template_id, "901");
  assert.equal(typeof sent.template_id, "string");
  assert.equal(sent.quantity_type === "count" ? sent.quantity : null, 2);
});
