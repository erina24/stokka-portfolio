"""Validate model output against database masters and expiry rules."""

import json
import re
from datetime import date

from pydantic import ValidationError

from schemas.photo_scan import StockScanCandidate, StockScanResponse
from services.photo_scan_errors import GemmaAnswerFormatError, GemmaAnswerJSONError


_EXPIRY_TYPES_BY_LABEL = {
    "賞味期限": "best_before",
    "best before": "best_before",
    "best-before": "best_before",
    "消費期限": "use_by",
    "use by": "use_by",
    "use-by": "use_by",
}
_MFG_LABELS = {"製造日", "製造年月日", "製造年月", "manufacture date", "manufacturing date", "mfg"}
_UNKNOWN_TEXT = {"", "不明", "不明です", "unknown", "n/a"}


def _observed_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text.lower() not in _UNKNOWN_TEXT else None


def parse_gemma_scan_answer(
    answer: str,
    categories: list[tuple[str, str, str | None, str | None]],
) -> StockScanResponse:
    try:
        result = json.loads(answer)
        if not isinstance(result, dict):
            raise GemmaAnswerFormatError("回答: JSONオブジェクトが必要")
        status = result.get("status")
        candidate_data = result.get("candidate")
        review_fields = result.get("review_fields")

        if not isinstance(review_fields, list):
            raise GemmaAnswerFormatError("review_fields: 配列が必要")
        if any(not isinstance(field, str) for field in review_fields):
            raise GemmaAnswerFormatError("review_fields: 文字列が必要")

        if status == "unreadable":
            if candidate_data is not None or review_fields:
                diagnostics = []
                if candidate_data is not None:
                    diagnostics.append("candidate: nullが必要")
                if review_fields:
                    diagnostics.append("review_fields: 空配列が必要")
                raise GemmaAnswerFormatError(*diagnostics)
            return StockScanResponse(
                status="unreadable",
                candidate=None,
                review_fields=[],
                message="読み取れませんでした。手入力してください",
            )

        if status != "needs_review":
            raise GemmaAnswerFormatError("status: 許可されていない値")
        if not isinstance(candidate_data, dict):
            raise GemmaAnswerFormatError("candidate: オブジェクトが必要")

        field_names = set(StockScanCandidate.model_fields)
        # Ignore unrecognized model output keys; only validate and return API fields.
        candidate_data = {
            field: value
            for field, value in candidate_data.items()
            if field in field_names
        }

        normalized_data = {}
        for field in field_names:
            value = candidate_data.get(field)
            if isinstance(value, str) and value.strip().lower() in _UNKNOWN_TEXT:
                value = None
            normalized_data[field] = value

        observations = result.get("observations")
        if not isinstance(observations, dict):
            observations = {}
        normalized_data["name"] = _observed_text(observations.get("product_name_text"))
        label = _observed_text(observations.get("expiry_label_text"))
        label = " ".join(label.lower().split()) if label else ""
        normalized_data["expiry_type"] = _EXPIRY_TYPES_BY_LABEL.get(label)
        if label in _MFG_LABELS:
            normalized_data["expires_on"] = None
            normalized_data["expiry_precision"] = None

        if normalized_data["quantity_type"] == "bulk" and (
            normalized_data["quantity"] is not None
            or normalized_data["unit_code"] is not None
        ):
            normalized_data["quantity_type"] = None
            normalized_data["quantity"] = None
            normalized_data["unit_code"] = None

        try:
            candidate = StockScanCandidate(**normalized_data)
        except ValidationError as error:
            reasons_by_type = {
                "type_error.integer": "整数が必要",
                "int_type": "整数が必要",
                "type_error.str": "文字列が必要",
                "string_type": "文字列が必要",
                "value_error.const": "許可されていない値",
                "literal_error": "許可されていない値",
                "value_error.number.not_ge": "範囲外の値",
                "value_error.number.not_le": "範囲外の値",
                "greater_than_equal": "範囲外の値",
                "less_than_equal": "範囲外の値",
            }
            allowed_fields = set(StockScanCandidate.model_fields)
            diagnostics = []
            for item in error.errors():
                field = item["loc"][0] if item.get("loc") else None
                if field in allowed_fields:
                    reason = reasons_by_type.get(item.get("type"), "形式が不正")
                    diagnostic = f"{field}: {reason}"
                    if diagnostic not in diagnostics:
                        diagnostics.append(diagnostic)
            raise GemmaAnswerFormatError(
                *(diagnostics or ["candidate: 項目または型が不正"])
            ) from None
        major_codes = {major for major, _, _, _ in categories}
        minor_parents = {minor: major for major, _, minor, _ in categories if minor is not None}
        major = candidate.category_major_code
        minor = candidate.category_minor_code
        if major not in major_codes:
            major = None
        if major is None or minor_parents.get(minor) != major:
            minor = None
        classification_needs_review = (
            major != candidate.category_major_code or minor != candidate.category_minor_code
        )
        candidate = candidate.model_copy(update={
            "category_major_code": major,
            "category_minor_code": minor,
            "category_major_custom": candidate.category_major_custom if major == "other" else None,
        })

        expiry_needs_review = label in _MFG_LABELS
        confirmed_month = False
        if candidate.expires_on is not None:
            if re.fullmatch(r"\d{4}-\d{2}", candidate.expires_on):
                year, month = map(int, candidate.expires_on.split("-"))
                try:
                    date(year, month, 1)
                except ValueError:
                    expiry_needs_review = True
                if candidate.expiry_precision not in (None, "month"):
                    expiry_needs_review = True
                if not expiry_needs_review:
                    confirmed_month = candidate.expiry_precision == "month"
                    candidate = candidate.model_copy(update={"expiry_precision": "month"})
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate.expires_on):
                try:
                    date.fromisoformat(candidate.expires_on)
                except ValueError:
                    expiry_needs_review = True
                if candidate.expiry_precision not in (None, "day"):
                    expiry_needs_review = True
                if not expiry_needs_review:
                    candidate = candidate.model_copy(update={"expiry_precision": "day"})
            else:
                expiry_needs_review = True
            if expiry_needs_review:
                candidate = candidate.model_copy(
                    update={"expires_on": None, "expiry_precision": None}
                )
        elif candidate.expiry_precision is not None:
            candidate = candidate.model_copy(update={"expiry_precision": None})
            expiry_needs_review = True

        if not any((
            candidate.name,
            candidate.category_major_code,
            candidate.category_minor_code,
            candidate.quantity,
            candidate.expires_on,
            candidate.expiry_type,
        )) and not (expiry_needs_review or classification_needs_review):
            return StockScanResponse(
                status="unreadable",
                candidate=None,
                review_fields=[],
                message="読み取れませんでした。手入力してください",
            )

        allowed_review_fields = set(StockScanCandidate.model_fields)
        if set(review_fields) - allowed_review_fields:
            raise GemmaAnswerFormatError("review_fields: 未対応の項目があります")
        review_set = set(review_fields)
        if confirmed_month:
            review_set.difference_update(("expires_on", "expiry_precision"))
        if major != "other":
            review_set.discard("category_major_custom")
        required_review_values = {
            "name": candidate.name,
            "category_major_code": candidate.category_major_code,
            "category_minor_code": candidate.category_minor_code,
            "quantity_type": candidate.quantity_type,
            "expiry_type": candidate.expiry_type,
        }
        for field, value in required_review_values.items():
            if value is None:
                review_set.add(field)
        if candidate.expires_on is None:
            review_set.update(("expires_on", "expiry_precision"))
        elif candidate.expiry_precision == "day":
            # Calendar validation cannot verify the printed day (e.g. 1 vs 10).
            review_set.add("expires_on")
        if candidate.category_major_code == "other" and candidate.category_major_custom is None:
            review_set.add("category_major_custom")
        if candidate.quantity_type == "count":
            if candidate.quantity is None:
                review_set.add("quantity")
            if candidate.unit_code is None:
                review_set.add("unit_code")
        elif candidate.quantity_type is None:
            review_set.update(("quantity", "unit_code"))
        ordered_review_fields = [
            field for field in StockScanCandidate.model_fields if field in review_set
        ]
        labels = {
            "name": "商品名",
            "category_major_code": "大分類",
            "category_major_custom": "そのほかの内容",
            "category_minor_code": "小分類",
            "quantity_type": "数量の管理方法",
            "quantity": "数量",
            "unit_code": "単位",
            "expires_on": "期限",
            "expiry_precision": "期限の精度",
            "expiry_type": "期限の種類",
        }
        message = (
            f"{'・'.join(labels[field] for field in ordered_review_fields)}を確認してください"
            if ordered_review_fields
            else "読み取り結果を確認してください"
        )
        return StockScanResponse(
            status="needs_review",
            candidate=candidate,
            review_fields=ordered_review_fields,
            message=message,
        )
    except json.JSONDecodeError:
        raise GemmaAnswerJSONError("Gemma 4の回答をJSONとして解析できません") from None
    except GemmaAnswerFormatError:
        raise
    except (TypeError, ValueError, ValidationError):
        raise GemmaAnswerFormatError("candidate: 項目または型が不正") from None
