import {
  toStockCreateRequest,
  type StockFormConversion,
  type StockFormErrors,
  type StockRegistrationFormValues,
} from "./to-stock-create-request";

/** Minimal structural form fields needed to bridge #65 to #46. */
export type StockFormPayloadValues = Omit<StockRegistrationFormValues, "expiry_precision"> & {
  month_only: boolean;
  expires_month: string;
};

export type StockFormPayloadReviewField = keyof StockFormPayloadValues | "expiry_precision";
export type StockFormPayloadErrors = Partial<
  Record<keyof StockFormPayloadValues | "expiry", string>
>;

/** Keep the stock screen’s trim behavior and delegate validation and payload creation. */
export function toStockCreateRequestFromForm(
  values: Readonly<StockFormPayloadValues>,
  reviewFields: readonly StockFormPayloadReviewField[] = [],
  source?: "photo",
): StockFormConversion {
  const { month_only, expires_month, ...formValues } = values;
  const converterValues: StockRegistrationFormValues = {
    ...formValues,
    name: formValues.name.trim(),
    category_major_custom: formValues.category_major_custom.trim(),
    expires_on: month_only ? expires_month : values.expires_on,
    expiry_precision: month_only ? "month" : "day",
  };
  const converterReviewFields = reviewFields.map((field) => {
    if (field === "month_only") return "expiry_precision";
    if (field === "expires_month") return "expires_on";
    return field as keyof StockRegistrationFormValues;
  });

  return toStockCreateRequest(converterValues, converterReviewFields, source);
}

/** Map #46 validation keys to the corresponding #65 form field names. */
export function mapStockFormErrors(errors: StockFormErrors): StockFormPayloadErrors {
  const mapped: StockFormPayloadErrors = {};
  for (const [field, message] of Object.entries(errors)) {
    const target =
      field === "expires_on" || field === "expiry_precision"
        ? "expiry"
        : field === "content_unit"
          ? "content_amount"
          : (field as keyof StockFormPayloadValues);
    mapped[target] ??= message;
  }
  return mapped;
}
