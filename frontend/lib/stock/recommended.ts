import type { ContentUnit, QuantityType, StockCreate } from "./types";

export type StockTemplate = {
  template_id: string;
  name: string;
  quantity_type: QuantityType;
  category_major_code: string;
  category_minor_code: string | null;
  unit_code: string | null;
  content_amount: number | null;
  content_unit: ContentUnit | null;
  is_recommended: boolean;
  stockpile_group_code: string | null;
  stockpile_group_name: string | null;
};

type TemplateCreate = StockCreate & { input_method: "template"; template_id: string };
type RegistrationFailure = "invalid" | "unauthorized" | "unknown";
export type RegistrationResult = "saved" | RegistrationFailure;

export function registrationFailure(status: unknown): RegistrationFailure {
  if (status === 401) return "unauthorized";
  if (status === 422) return "invalid";
  return "unknown";
}

function templateCreate(item: StockTemplate): TemplateCreate | null {
  const custom =
    item.category_major_code === "other" && item.category_minor_code === null ? item.name : null;
  if (
    !item.name.trim() ||
    [...item.name].length > 50 ||
    (custom !== null && [...custom].length > 20) ||
    (item.content_amount === null) !== (item.content_unit === null)
  ) {
    return null;
  }
  const base = {
    input_method: "template" as const,
    template_id: item.template_id,
    name: item.name,
    category_major_code: item.category_major_code,
    category_minor_code: item.category_minor_code,
    category_major_custom: custom,
    content_amount: item.content_amount,
    content_unit: item.content_unit,
    storage_location_code: null,
    expires_on: null,
    expiry_precision: null,
    expiry_type: null,
  };
  if (item.quantity_type === "bulk") {
    return { ...base, quantity_type: "bulk", remaining_level: "empty" };
  }
  return item.unit_code
    ? { ...base, quantity_type: "count", quantity: 0, unit_code: item.unit_code }
    : null;
}

export function canRegister(result: RegistrationResult | undefined): boolean {
  return result !== "saved" && result !== "unknown";
}

export async function registerSelected(
  items: readonly StockTemplate[],
  selected: ReadonlySet<string>,
  previous: ReadonlyMap<string, RegistrationResult>,
  save: (payload: TemplateCreate) => Promise<unknown>,
  classify: (error: unknown) => RegistrationFailure,
): Promise<Map<string, RegistrationResult>> {
  const results = new Map(previous);
  for (const item of items) {
    const id = item.template_id;
    if (!selected.has(id) || !canRegister(results.get(id))) continue;
    const payload = templateCreate(item);
    if (!payload) {
      results.set(id, "invalid");
      continue;
    }
    try {
      await save(payload);
      results.set(id, "saved");
    } catch (error) {
      const failure = classify(error);
      results.set(id, failure);
      if (failure !== "invalid") break;
    }
  }
  return results;
}

type TemplateGroup = { code: string | null; name: string; items: StockTemplate[] };

const groupOrder = ["water", "staple", "main_dish", "side_dish", "ready_to_eat"];

export function groupTemplates(items: readonly StockTemplate[]): TemplateGroup[] {
  const groups = new Map<string | null, TemplateGroup>();
  for (const item of items) {
    const code = item.stockpile_group_code;
    let group = groups.get(code);
    if (!group) {
      group = {
        code,
        name: code === null ? "そのほか" : (item.stockpile_group_name ?? code),
        items: [],
      };
      groups.set(code, group);
    }
    group.items.push(item);
  }

  function order(code: string | null) {
    if (code === null) return groupOrder.length + 1;
    const index = groupOrder.indexOf(code);
    return index === -1 ? groupOrder.length : index;
  }
  return [...groups.values()].sort((a, b) => order(a.code) - order(b.code));
}

export function initialSelection(items: readonly StockTemplate[]): Set<string> {
  return new Set(items.filter((item) => item.is_recommended).map((item) => item.template_id));
}

export function toggleSelection(selected: ReadonlySet<string>, id: string): Set<string> {
  const next = new Set(selected);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}
