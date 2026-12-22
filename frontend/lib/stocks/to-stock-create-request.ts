import type { ExpiryType, RemainingLevel } from "../stock/types";

/** Form strings -> POST /v1/stocks JSON. No network, state changes or master lookup. */
export type StockRegistrationFormValues = {
  name: string;
  category_major_code: string;
  category_major_custom: string;
  category_minor_code: string;
  quantity_type: string;
  quantity: string;
  unit_code: string;
  remaining_level: string;
  expires_on: string;
  expiry_precision: string;
  expiry_type: string;
  storage_location_code: string;
  content_amount?: string;
  content_unit?: string;
};

type CommonRequest = {
  name: string;
  category_major_code: string;
  category_major_custom: string | null;
  category_minor_code: string | null;
  storage_location_code: string | null;
  expires_on: string | null;
  expiry_precision: "day" | "month" | null;
  expiry_type: ExpiryType | null;
  content_amount: number | null;
  content_unit: "g" | "ml" | null;
  input_method?: "photo";
  template_id?: null;
};

export type StockCreateRequest = CommonRequest &
  (
    | { quantity_type: "count"; quantity: number; unit_code: string; remaining_level?: never }
    | {
        quantity_type: "bulk";
        remaining_level: RemainingLevel;
        quantity?: never;
        unit_code?: never;
      }
  );

export type StockFormErrors = Partial<Record<keyof StockRegistrationFormValues, string>>;
export type StockFormConversion =
  { ok: true; payload: StockCreateRequest } | { ok: false; errors: StockFormErrors };

function monthLength(year: number, month: number): number {
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  return [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
}

function expiryDate(value: string, precision: string): string | null {
  const pattern = precision === "month" ? /^(\d{4})-(\d{2})$/ : /^(\d{4})-(\d{2})-(\d{2})$/;
  const match = pattern.exec(value);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (year < 1 || month < 1 || month > 12) return null;
  const lastDay = monthLength(year, month);
  if (precision === "month") return `${value}-${lastDay}`;
  const day = Number(match[3]);
  return day >= 1 && day <= lastDay ? value : null;
}

/** Only caller-confirmed values belong here; pass remaining review fields explicitly. */
export function toStockCreateRequest(
  values: Readonly<StockRegistrationFormValues>,
  reviewFields: readonly (keyof StockRegistrationFormValues)[] = [],
  source?: "photo",
): StockFormConversion {
  const errors: StockFormErrors = {};
  if (!values.name.trim() || Array.from(values.name).length > 50) {
    errors.name = "商品名を1〜50文字で入力してください";
  }
  const major = values.category_major_code.trim();
  if (!major) errors.category_major_code = "食材分類を選んでください";
  const minor = values.category_minor_code.trim() || null;
  const custom =
    major === "other" && !(source === "photo" && minor && !values.category_major_custom.trim())
      ? values.category_major_custom
      : null;
  if (custom !== null && (!custom.trim() || Array.from(custom).length > 20)) {
    errors.category_major_custom = "分類名を1〜20文字で入れてください";
  }

  const undated =
    source === "photo" &&
    values.expires_on === "" &&
    (values.quantity_type === "count"
      ? /^0+$/.test(values.quantity.trim())
      : values.quantity_type === "bulk" && values.remaining_level === "empty");
  const precision = values.expiry_precision;
  if (precision !== "day" && precision !== "month") {
    errors.expiry_precision = "期限の精度を選択してください";
  }
  const expiresOn = expiryDate(values.expires_on, precision);
  if (!expiresOn && !undated) errors.expires_on = "期限を正しい年月または年月日で入力してください";
  const expiryType = values.expiry_type;
  if (
    expiryType !== "" &&
    expiryType !== "best_before" &&
    expiryType !== "use_by" &&
    expiryType !== "estimated"
  ) {
    errors.expiry_type = "期限の種類を確認してください";
  }

  const amountText = (values.content_amount ?? "").trim();
  const amountUnit = values.content_unit ?? "";
  let amount: number | null = null;
  if (amountText || amountUnit) {
    amount = Number(amountText);
    const pairError = "内容量は数と単位(g・mL)をセットで入れてください";
    if (!amountText) {
      errors.content_amount = pairError;
    } else if (
      !/^\d+(?:\.\d{1,2})?$/.test(amountText) ||
      !Number.isFinite(amount) ||
      amount <= 0 ||
      amount > 999999.99
    ) {
      errors.content_amount = "内容量は0より大きく999999.99以下、小数2桁までで入力してください";
    }
    if (!amountUnit) {
      errors.content_unit = pairError;
    } else if (amountUnit !== "g" && amountUnit !== "ml") {
      errors.content_unit = "内容量の単位を選択してください";
    }
  }

  const quantityType = values.quantity_type;
  const quantityText = values.quantity.trim();
  const quantity = Number(quantityText);
  const unit = values.unit_code.trim();
  const level = values.remaining_level;
  if (quantityType === "count") {
    if (!/^\d+$/.test(quantityText) || !Number.isInteger(quantity) || quantity > 999) {
      errors.quantity = "個数を0〜999の整数で入力してください";
    }
    if (!unit) errors.unit_code = "単位を選択してください";
  } else if (quantityType === "bulk") {
    if (
      level !== "full" &&
      level !== "half" &&
      level !== "low" &&
      !(source === "photo" && level === "empty")
    ) {
      errors.remaining_level = "登録時の残量を選択してください";
    }
  } else errors.quantity_type = "数量の管理方法を選択してください";

  for (const field of reviewFields) errors[field] ??= "読み取り候補を確認してください";
  if (Object.keys(errors).length) return { ok: false, errors };

  const common: CommonRequest = {
    name: values.name,
    category_major_code: major,
    category_major_custom: custom,
    category_minor_code: minor,
    storage_location_code: values.storage_location_code.trim() || null,
    expires_on: expiresOn,
    expiry_precision: undated ? null : (precision as CommonRequest["expiry_precision"]),
    expiry_type: undated || expiryType === "" ? null : (expiryType as ExpiryType),
    ...(source === "photo" ? { input_method: source, template_id: null } : {}),
    content_amount: amount,
    content_unit: amountUnit === "" ? null : (amountUnit as CommonRequest["content_unit"]),
  };
  // Construct a fresh allowlisted object: never spread AI output or form metadata.
  return quantityType === "count"
    ? { ok: true, payload: { ...common, quantity_type: "count", quantity, unit_code: unit } }
    : {
        ok: true,
        payload: {
          ...common,
          quantity_type: "bulk",
          remaining_level: level as RemainingLevel,
        },
      };
}
