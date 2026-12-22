import { EMPTY_FORM, type StockForm } from "./form";
import { FALLBACK_OPTIONS, labelOf } from "./options";
import type { StockTemplate } from "./recommended";
import type { MinorOption, StockCreate } from "./types";

// UI-006「食品から選ぶ」(食品のひな形 #133)で使う部品。
// モック v1.0 の「食品から選ぶ」: 近い食品を選ぶ → 登録画面に名前・分類・単位が入る → 数量と期限を入れて保存。
// ひな形の一覧は GET /v1/stock-templates(#72)。保存するときは input_method "template" と
// template_id(文字列)をつける(#114 の宿題)。

/** 登録画面へ渡すときの URL(/items/new?template=ID) */
export function templateHref(templateId: string): string {
  return `/items/new?template=${encodeURIComponent(templateId)}`;
}

/** 一覧の2行目(小分類の名前。なければ大分類の名前) */
export function templateSubLabel(
  item: StockTemplate,
  minors: readonly MinorOption[] = FALLBACK_OPTIONS.minor_categories,
): string {
  if (item.category_minor_code) {
    const minor = minors.find((m) => m.code === item.category_minor_code);
    if (minor) return minor.label;
  }
  return labelOf(FALLBACK_OPTIONS.major_categories, item.category_major_code) ?? "";
}

/**
 * ひな形から登録画面の入力欄を作る。
 * 数量・期限・保管場所は人が入れる(モックどおり、ひな形からは入れない)。
 */
export function templateToForm(item: StockTemplate, base: StockForm = EMPTY_FORM): StockForm {
  const isOther = item.category_major_code === "other" && item.category_minor_code === null;
  return {
    ...base,
    name: item.name,
    category_major_code: item.category_major_code,
    category_major_custom: isOther ? item.name : "",
    category_minor_code: item.category_minor_code ?? "",
    quantity_type: item.quantity_type,
    unit_code: item.quantity_type === "count" ? (item.unit_code ?? "") : "",
    content_amount: item.content_amount === null ? "" : String(item.content_amount),
    content_unit: item.content_unit ?? "",
  };
}

export type TemplateStockCreate = StockCreate & { input_method: "template"; template_id: string };

/** 保存する中身に「ひな形から入れた」印をつける(template_id は文字列のまま) */
export function withTemplate(payload: StockCreate, templateId: string): TemplateStockCreate {
  return { ...payload, input_method: "template", template_id: templateId };
}

// お試し(mock)モードで出すひな形。モック v1.0 の4つと同じ。
export const MOCK_TEMPLATES: StockTemplate[] = [
  ["901", "サバ水煮缶", "fish", "canned_fish_in_water", "can", "main_dish", "主菜"],
  ["902", "パックごはん", "staple", "packaged_rice", "piece", "staple", "主食"],
  ["903", "レトルトカレー", "retort", "retort_curry", "bag", "main_dish", "主菜"],
  ["904", "水", "drinks", "drinking_water", "bottle", "water", "水"],
].map(([template_id, name, major, minor, unit, group, groupName]) => ({
  template_id,
  name,
  quantity_type: "count" as const,
  category_major_code: major,
  category_minor_code: minor,
  unit_code: unit,
  content_amount: null,
  content_unit: null,
  is_recommended: false,
  stockpile_group_code: group,
  stockpile_group_name: groupName,
}));
