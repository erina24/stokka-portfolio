import type { ScanCandidate } from "../stockScan";
import type { StockFormPayloadErrors } from "../stocks/stock-form-payload";
import type { ContentUnit, ExpiryType, QuantityType, RemainingLevel, StockOptions } from "./types";

// 登録画面(UI-006)の入力欄の値。入力中は文字列で持ち、保存のときに API の形へ直す。
export type StockForm = {
  name: string;
  category_major_code: string;
  category_major_custom: string;
  category_minor_code: string;
  quantity_type: QuantityType;
  quantity: string;
  unit_code: string;
  remaining_level: RemainingLevel | "";
  month_only: boolean; // 「日がわからない」
  expires_on: string; // YYYY-MM-DD(日まで入れるとき)
  expires_month: string; // YYYY-MM(年・月だけのとき)
  expiry_type: ExpiryType | "";
  storage_location_code: string;
  content_amount: string;
  content_unit: ContentUnit | "";
};

export const EMPTY_FORM: StockForm = {
  name: "",
  category_major_code: "",
  category_major_custom: "",
  category_minor_code: "",
  quantity_type: "count",
  quantity: "1",
  unit_code: "",
  remaining_level: "",
  month_only: false,
  expires_on: "",
  expires_month: "",
  expiry_type: "best_before", // はじめは「賞味期限」(画面設計 UI-006)
  storage_location_code: "",
  content_amount: "",
  content_unit: "",
};

export type FormErrors = StockFormPayloadErrors;

/** Apply editable candidates using only codes present in the stock form's current options. */
export function formWithPhotoCandidate(
  draft: StockForm,
  candidate: ScanCandidate,
  options: StockOptions,
): StockForm {
  const major = options.major_categories.find(
    (item) => item.code === candidate.category_major_code,
  );
  const minor = options.minor_categories.find(
    (item) => item.code === candidate.category_minor_code && item.major_code === major?.code,
  );
  const unit = options.units.find((item) => item.code === candidate.unit_code);
  const monthOnly = candidate.expiry_precision === "month";
  return {
    ...draft,
    name: candidate.name ?? "",
    category_major_code: major?.code ?? "",
    category_minor_code: minor?.code ?? "",
    category_major_custom:
      major?.code === "other" && !minor ? (candidate.category_major_custom ?? "") : "",
    quantity_type: candidate.quantity_type ?? "count",
    quantity: candidate.quantity?.toString() ?? "",
    unit_code: unit?.code ?? "",
    remaining_level: "",
    month_only: monthOnly,
    expires_on: monthOnly ? "" : (candidate.expires_on ?? ""),
    expires_month: monthOnly ? (candidate.expires_on ?? "") : "",
    expiry_type: candidate.expiry_type ?? "",
  };
}
