import { EMPTY_FORM, type StockForm } from "./form";
import { tagsOf } from "./tags";
import type { Stock, StockCreate, StockPatch } from "./types";
import { toStockCreateRequestFromForm } from "../stocks/stock-form-payload";

// 備蓄の修正(UI-006 の修正・モック v1.0 の「備蓄を修正」)で使う変換。

/** いまの備蓄を、登録画面と同じ入力欄の値にする */
export function stockToForm(stock: Stock): StockForm {
  const monthOnly = stock.expiry_precision === "month";
  return {
    ...EMPTY_FORM,
    name: stock.name,
    category_major_code: stock.category_major_code,
    category_major_custom: stock.category_major_custom ?? "",
    category_minor_code: stock.category_minor_code ?? "",
    quantity_type: stock.quantity_type,
    quantity: stock.quantity === null ? "" : String(stock.quantity),
    unit_code: stock.unit_code ?? "",
    remaining_level: stock.remaining_level ?? "",
    month_only: monthOnly,
    expires_on: !monthOnly && stock.expires_on ? stock.expires_on : "",
    // 年・月だけのときは、その月の最後の日で入っている(例 2027-03-31 → 2027-03)
    expires_month: monthOnly && stock.expires_on ? stock.expires_on.slice(0, 7) : "",
    // 期限なしの在庫(おすすめから登録など)に日付を入れるときは、登録と同じく「賞味期限」から始める
    expiry_type: stock.expiry_type ?? (stock.expires_on ? "" : "best_before"),
    storage_location_code: stock.storage_location_code ?? "",
    content_amount: stock.content_amount === null ? "" : String(stock.content_amount),
    content_unit: stock.content_unit ?? "",
  };
}

/**
 * 修正画面の入力を確かめて、保存する中身にする。
 * 修正では、在庫が0・「なくなった」のときに期限を空にできる(モック v1.0 の「備蓄を修正」)。
 * この決まりは写真の読み取り候補と同じなので、同じ確かめ方を使い、写真の印(input_method)は外す。
 */
export function toStockEditRequest(form: StockForm) {
  const result = toStockCreateRequestFromForm(form, [], "photo");
  if (!result.ok) return result;
  const { input_method: _method, template_id: _template, ...payload } = result.payload;
  return { ok: true as const, payload: payload as StockCreate };
}

/** PATCH で送る形にする(開いたときの version と、いまのタグを付ける) */
export function toStockPatch(payload: StockCreate, stock: Stock, tags: string[]): StockPatch {
  const { input_method: _method, template_id: _template, tags: _tags, ...rest } = payload;
  return { ...rest, expected_version: stock.version, tags } as StockPatch;
}

/** タグを変えたか(変えていなければ、無料の家庭でもそのまま保存できる) */
export function tagsChanged(stock: Stock, tags: string[]): boolean {
  const before = tagsOf(stock);
  return before.length !== tags.length || before.some((name) => !tags.includes(name));
}
