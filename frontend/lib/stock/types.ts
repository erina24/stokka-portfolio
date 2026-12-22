// 在庫(Stock)の型。API設計 §3-1「共通項目」と同じ名前・形にしています。
// ID はAPIでは数字の文字列です(数値として扱わない)。

export type QuantityType = "count" | "bulk";
export type RemainingLevel = "full" | "half" | "low" | "empty";
export type ExpiryPrecision = "day" | "month";
export type ExpiryType = "best_before" | "use_by" | "estimated"; // estimated = 目安(お米など)
export type ContentUnit = "g" | "ml";

export type Stock = {
  id: string;
  version: number;
  name: string;
  quantity_type: QuantityType;
  quantity: number | null;
  unit_code: string | null;
  remaining_level: RemainingLevel | null;
  content_amount: number | null;
  content_unit: ContentUnit | null;
  // 期限なしの在庫(数量0・なくなった、のときだけ)は、この3つがそろって null(#91)
  expires_on: string | null; // YYYY-MM-DD
  expiry_precision: ExpiryPrecision | null;
  expiry_type: ExpiryType | null;
  category_major_code: string;
  category_major_custom: string | null;
  category_minor_code: string | null;
  storage_location_code: string | null;
  // 用途タグ(#134)。# なしの名前。API はいつも返す(古いお試しデータには ないことがある)
  tags?: string[];
};

// POST /v1/stocks で送る形(id・version はサーバーが決める)。
// backend/schemas/stock.py に合わせて、数で管理のときは remaining_level を、
// 大袋のときは quantity・unit_code を「null でも送らない」(送ると 422)。
type StockCreateBase = Omit<
  Stock,
  | "id"
  | "version"
  | "quantity_type"
  | "quantity"
  | "unit_code"
  | "remaining_level"
  | "expires_on"
  | "expiry_precision"
> & {
  expires_on: string | null;
  expiry_precision: ExpiryPrecision | null;
  input_method?: "photo" | "manual" | "template";
  template_id?: string | null;
};
export type StockCreate =
  | (StockCreateBase & { quantity_type: "count"; quantity: number; unit_code: string })
  | (StockCreateBase & { quantity_type: "bulk"; remaining_level: RemainingLevel });

// GET /v1/stock-options の形(API設計 §4-1)
export type Option = { code: string; label: string };
export type MinorOption = Option & { major_code: string };
export type StockOptions = {
  major_categories: Option[];
  minor_categories: MinorOption[];
  units: Option[];
  storage_locations: Option[];
};

// PATCH /v1/stocks/{id} で送る形(API設計 §3-4・backend/schemas/stock.py の StockPatchRequest)。
// 修正画面(UI-006 の修正)は、変えていない項目も今の値のまま入れて送る。
// - expected_version:開いたときの version。ほかで変わっていたら 409 STOCK_CONFLICT
// - 期限を消すときは expires_on・expiry_precision・expiry_type の3つとも null
// - そのほか(other)から別の分類へ変えるときは category_major_custom: null も送る(#128)
// - tags:配列で丸ごと入れかえ。変えていなければ、無料の家庭でもそのまま保存できる
// (数で管理・大袋のどちらの形も残すため、1つずつ Omit する)
type OmitEach<T, K extends PropertyKey> = T extends unknown ? Omit<T, K> : never;
export type StockPatch = OmitEach<StockCreate, "input_method" | "template_id" | "tags"> & {
  expected_version: number;
  tags: string[];
};
