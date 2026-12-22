"""Stock schemas from agreed API design §3 (v0.3.6) and DB design §4-5.

Master-code existence and relationships require the database and are validated
by the API service later. No master list or database access belongs here.
The explicit three-null expiry input contract has been agreed with the UI owners;
DB invariants apply independently of that request representation.
"""

from calendar import monthrange
from datetime import date
from decimal import Decimal
import re
from typing import Annotated, Literal
import unicodedata

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator


# 用途タグ(#134・DB設計 4-5b/4-5c)。数の上限は API設計 §3-6 の合意(12/5)。
TAG_NAME_MAX_LENGTH = 20
TAGS_PER_STOCK = 5


def _normalize_tag_name(value: str) -> str:
    """前後の空白を取り、先頭の「#」「＃」を1つだけ外す(DB には # なしで入れる)。"""
    name = value.strip()
    if name[:1] in ("#", "＃"):
        name = name[1:].strip()
    if not name:
        raise ValueError("tag must not be empty")
    if name[:1] in ("#", "＃"):
        raise ValueError("tag must not start with # after removing one")
    if len(name) > TAG_NAME_MAX_LENGTH:
        raise ValueError(f"tag must be at most {TAG_NAME_MAX_LENGTH} characters")
    if any(unicodedata.category(char) == "Cc" for char in name):
        raise ValueError("tag must not contain control characters")
    return name


TagName = Annotated[str, Field(strict=True), AfterValidator(_normalize_tag_name)]


def _dedupe_tags(value: list[str] | None) -> list[str] | None:
    """同じ名前は1つにまとめ(最初の順番を残す)、まとめたあとで1在庫の上限を見る。"""
    if value is None:
        return None
    names = list(dict.fromkeys(value))
    if len(names) > TAGS_PER_STOCK:
        raise ValueError(f"a stock can have at most {TAGS_PER_STOCK} tags")
    return names


def _validate_expiry(
    expires_on: date | None,
    expiry_precision: str | None,
    expiry_type: str | None,
    *,
    is_empty: bool,
) -> None:
    """DB v0.4 full-state invariants, shared by POST and merged PATCH/GET."""
    if expires_on is None:
        if not is_empty:
            raise ValueError("non-empty stock requires expires_on")
        if expiry_precision is not None or expiry_type is not None:
            raise ValueError("undated stock requires null expiry_precision and expiry_type")
    else:
        if expiry_precision is None:
            raise ValueError("dated stock requires expiry_precision")
        if expiry_precision == "month" and expires_on.day != monthrange(expires_on.year, expires_on.month)[1]:
            raise ValueError("month precision requires the last day of the month")


def _validate_category(major: str, minor: str | None, custom: str | None) -> None:
    if major == "other":
        if minor is None and custom is None:
            raise ValueError("other requires category_minor_code or category_major_custom")
    elif custom is not None:
        raise ValueError("category_major_custom is only allowed for other")


def _create_category_schema(schema: dict) -> None:
    """Issue #127 permits custom-name omission only for other in POST."""
    schema["required"].remove("category_major_custom")
    schema["allOf"] = [{
        "if": {"properties": {"category_major_code": {"const": "other"}}, "required": ["category_major_code"]},
        "then": {"anyOf": [
            {"required": [field], "properties": {field: {"type": "string"}}}
            for field in ("category_minor_code", "category_major_custom")
        ]},
        "else": {"required": ["category_major_custom"]},
    }]


class StockCreateRequest(BaseModel):
    """Validated body for POST /v1/stocks; this does not persist a stock."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_create_category_schema)

    name: Annotated[str, Field(min_length=1, max_length=50)]
    quantity_type: Literal["count", "bulk"]
    quantity: Annotated[int, Field(strict=True, ge=0, le=999)] | None = None
    unit_code: Annotated[str, Field(min_length=1)] | None = None
    remaining_level: Literal["full", "half", "low", "empty"] | None = None
    content_amount: Annotated[
        float, Field(strict=True, allow_inf_nan=False, gt=0, le=999999.99)
    ] | None = None
    content_unit: Literal["g", "ml"] | None = None
    expires_on: date | None
    expiry_precision: Literal["day", "month"] | None = "day"
    # Section 3-2 requires these two keys explicitly, even when their value is null.
    expiry_type: Literal["best_before", "use_by", "estimated"] | None
    category_major_code: Annotated[str, Field(min_length=1)]
    category_major_custom: Annotated[str, Field(min_length=1, max_length=20)] | None
    category_minor_code: Annotated[str, Field(min_length=1)] | None = None
    storage_location_code: Annotated[str, Field(min_length=1)] | None = None
    input_method: Literal["manual", "template", "photo"] = "manual"
    template_id: Annotated[str, Field(strict=True)] | None = Field(default=None, validate_default=True)
    # 用途タグ(#134)。省略したら [](タグなし)。名前は # なしで返す
    tags: list[TagName] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str]) -> list[str]:
        return _dedupe_tags(value)

    @model_validator(mode="before")
    @classmethod
    def allow_other_custom_omission(cls, data: object) -> object:
        # Preserve explicit-null requirements for other major categories and do
        # not infer a custom category from the product or template name.
        if isinstance(data, dict) and data.get("category_major_code") == "other" and "category_major_custom" not in data:
            return {**data, "category_major_custom": None}
        return data

    @field_validator("template_id")
    @classmethod
    def validate_template_id_format(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not re.fullmatch(r"[0-9]+", value):
            raise ValueError("template_id must be an ASCII digit string")
        # Do not convert unbounded digit strings. Leading zeroes are permitted
        # by the agreed [0-9]+ contract and do not change the original input.
        significant = value.lstrip("0")
        if not significant or len(significant) > 19 or int(significant) > 9223372036854775807:
            raise ValueError("template_id must be positive and within bigint range")
        return value

    @field_validator("template_id")
    @classmethod
    def validate_registration_source(cls, value: str | None, info: ValidationInfo) -> str | None:
        method = info.data.get("input_method")
        # When input_method itself is invalid, report that field's own error.
        if method == "template" and value is None:
            raise ValueError("template input requires template_id")
        if method in ("manual", "photo") and value is not None:
            raise ValueError("template_id is only allowed for template input")
        return value

    @field_validator("name", "category_major_custom")
    @classmethod
    def validate_non_blank_name(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not consist only of whitespace")
        return value

    @field_validator("content_amount")
    @classmethod
    def validate_content_amount_precision(cls, value: float | None) -> float | None:
        # Check decimal places without rounding or using binary-float modulo.
        if value is not None and Decimal(str(value)).as_tuple().exponent < -2:
            raise ValueError("content_amount must have at most two decimal places")
        return value

    @field_validator("expires_on", mode="before")
    @classmethod
    def validate_date_format(cls, value: object) -> object:
        # Accept native dates for Python callers and YYYY-MM-DD for JSON callers.
        # Do not interpret numbers as Unix timestamps or normalize datetime input.
        if value is None or type(value) is date:
            return value
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return value
        raise ValueError("expires_on must be a YYYY-MM-DD date")

    @model_validator(mode="after")
    def validate_creation_rules(self) -> "StockCreateRequest":
        if self.quantity_type == "count":
            if self.quantity is None or self.unit_code is None:
                raise ValueError("count requires quantity and unit_code")
            if "remaining_level" in self.model_fields_set:
                raise ValueError("count must not include remaining_level, even null")
        else:
            if self.remaining_level is None:
                raise ValueError("bulk requires remaining_level")
            if {"quantity", "unit_code"} & self.model_fields_set:
                raise ValueError("bulk must not include quantity or unit_code, even null")

        _validate_expiry(self.expires_on, self.expiry_precision, self.expiry_type,
                         is_empty=self.quantity == 0 if self.quantity_type == "count"
                         else self.remaining_level == "empty")

        if (self.content_amount is None) != (self.content_unit is None):
            raise ValueError("content_amount and content_unit must be provided together")

        _validate_category(self.category_major_code, self.category_minor_code, self.category_major_custom)

        return self


class StockResponse(StockCreateRequest):
    """Full Stock including DB v0.4 null expiry; nullable keys must be present.

    Inherit scalar validation from creation, but replace its after-validator:
    stored stock includes inactive fields as null.
    Convert database IDs to digit strings before constructing this response.
    """

    # Response keys remain required; only POST allows conditional omission.
    model_config = ConfigDict(json_schema_extra=None)

    id: Annotated[str, Field(pattern=r"^[0-9]+$")]
    version: Annotated[int, Field(strict=True, ge=1)]
    quantity: Annotated[int, Field(strict=True, ge=0, le=999)] | None
    unit_code: Annotated[str, Field(min_length=1)] | None
    remaining_level: Literal["full", "half", "low", "empty"] | None
    content_amount: Annotated[
        float, Field(strict=True, allow_inf_nan=False, gt=0, le=999999.99)
    ] | None
    content_unit: Literal["g", "ml"] | None
    expiry_precision: Literal["day", "month"] | None
    category_minor_code: Annotated[str, Field(min_length=1)] | None
    storage_location_code: Annotated[str, Field(min_length=1)] | None
    input_method: Literal["manual", "template", "photo"]
    template_id: Annotated[str, Field(strict=True)] | None
    # タグがないときも [] を返す(null にしない)。順番は stock_tags.id の順
    tags: list[TagName]

    @model_validator(mode="before")
    @classmethod
    def allow_other_custom_omission(cls, data: object) -> object:
        return data

    @field_validator("template_id")
    @classmethod
    def validate_registration_source(cls, value: str | None, info: ValidationInfo) -> str | None:
        # Stored templates can be deleted (ON DELETE SET NULL). The response
        # preserves the origin and does not reapply POST's required-ID rule.
        return value

    @model_validator(mode="after")
    def validate_creation_rules(self) -> "StockResponse":
        # Override creation-only rules without changing StockCreateRequest.
        if self.quantity_type == "count":
            if self.quantity is None or self.unit_code is None or self.remaining_level is not None:
                raise ValueError("count requires quantity/unit_code and null remaining_level")
        elif self.remaining_level is None or self.quantity is not None or self.unit_code is not None:
            raise ValueError("bulk requires remaining_level and null quantity/unit_code")

        _validate_expiry(self.expires_on, self.expiry_precision, self.expiry_type,
                         is_empty=self.quantity == 0 if self.quantity_type == "count"
                         else self.remaining_level == "empty")
        if (self.content_amount is None) != (self.content_unit is None):
            raise ValueError("content_amount and content_unit must be provided together")
        _validate_category(self.category_major_code, self.category_minor_code, self.category_major_custom)
        return self


class StockListResponse(BaseModel):
    """The list API returns items explicitly, including an empty list."""

    model_config = ConfigDict(extra="forbid")

    items: list[StockResponse]


def _omit_patch_omission_default(json_schema: dict) -> None:
    """Do not publish the internal omission marker as an allowed API default."""
    json_schema.pop("default", None)


class StockPatchRequest(BaseModel):
    """PATCH differences including DB v0.4 null expiry; no database work.

    Serialize with exclude_unset=True to retain explicit null and omit unchanged
    fields. Non-nullable fields have unchecked None defaults only for omission;
    explicitly supplied null is rejected by their non-nullable annotations.
    The omission defaults are excluded from the generated JSON Schema only.
    Agreed UI contract: clearing expiry requires all three expiry keys set
    to null. Omission preserves current values; replenishing undated stock needs
    a date and precision, while expiry_type may remain null.

    After loading stock, revalidate the differences with
    model_validate(data, context={"current_stock": stock_response}) to check
    the resulting full state. This neither mutates stock nor checks/increments
    version. The service must atomically check expected_version during the write
    and clear inactive quantity fields when switching count/bulk (§3-4).
    Master-code existence/relationships and unagreed fields are not defined here.
    """

    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(strict=True, ge=1)]
    name: Annotated[str, Field(min_length=1, max_length=50)] = Field(
        default=None, json_schema_extra=_omit_patch_omission_default
    )
    quantity_type: Literal["count", "bulk"] = Field(default=None, json_schema_extra=_omit_patch_omission_default)
    quantity: Annotated[int, Field(strict=True, ge=0, le=999)] = Field(
        default=None, json_schema_extra=_omit_patch_omission_default
    )
    unit_code: Annotated[str, Field(min_length=1)] = Field(default=None, json_schema_extra=_omit_patch_omission_default)
    remaining_level: Literal["full", "half", "low", "empty"] = Field(
        default=None, json_schema_extra=_omit_patch_omission_default
    )
    content_amount: Annotated[
        float, Field(strict=True, allow_inf_nan=False, gt=0, le=999999.99)
    ] | None = None
    content_unit: Literal["g", "ml"] | None = None
    expires_on: date | None = Field(default=None, json_schema_extra=_omit_patch_omission_default)
    expiry_precision: Literal["day", "month"] | None = Field(
        default=None, json_schema_extra=_omit_patch_omission_default
    )
    expiry_type: Literal["best_before", "use_by", "estimated"] | None = None
    category_major_code: Annotated[str, Field(min_length=1)] = Field(
        default=None, json_schema_extra=_omit_patch_omission_default
    )
    category_major_custom: Annotated[str, Field(min_length=1, max_length=20)] | None = None
    category_minor_code: Annotated[str, Field(min_length=1)] | None = None
    storage_location_code: Annotated[str, Field(min_length=1)] | None = None
    # 省略 = タグは変えない/配列 = 丸ごと入れかえ/[] = 全部外す/null はだめ
    tags: list[TagName] = Field(default=None, json_schema_extra=_omit_patch_omission_default)

    @field_validator("name", "category_major_custom")
    @classmethod
    def validate_non_blank_name(cls, value: str | None) -> str | None:
        return StockCreateRequest.validate_non_blank_name(value)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str]) -> list[str]:
        return _dedupe_tags(value)

    @field_validator("content_amount")
    @classmethod
    def validate_content_amount_precision(cls, value: float | None) -> float | None:
        return StockCreateRequest.validate_content_amount_precision(value)

    @field_validator("expires_on", mode="before")
    @classmethod
    def validate_date_format(cls, value: object) -> object:
        return StockCreateRequest.validate_date_format(value)

    @model_validator(mode="after")
    def validate_patch_rules(self, info: ValidationInfo) -> "StockPatchRequest":
        fields = self.model_fields_set
        # Agreed request representation. Full-state DB invariants remain in
        # _validate_expiry, independently of this three-key input requirement.
        if any(field in fields and getattr(self, field) is None for field in ("expires_on", "expiry_precision")):
            expiry_fields = {"expires_on", "expiry_precision", "expiry_type"}
            if not expiry_fields <= fields or any(getattr(self, field) is not None for field in expiry_fields):
                raise ValueError("clearing expiry requires all three expiry fields explicitly null")
        if self.quantity_type == "count" and "remaining_level" in fields:
            raise ValueError("count must not include remaining_level")
        if self.quantity_type == "bulk" and {"quantity", "unit_code"} & fields:
            raise ValueError("bulk must not include quantity or unit_code")
        if self.expiry_precision == "month" and "expires_on" in fields and self.expires_on is not None:
            if self.expires_on.day != monthrange(self.expires_on.year, self.expires_on.month)[1]:
                raise ValueError("month precision requires the last day of the month")
        if {"content_amount", "content_unit"} <= fields:
            if (self.content_amount is None) != (self.content_unit is None):
                raise ValueError("content_amount and content_unit must be provided together")

        # Some differences are only valid for a particular existing Stock.
        if isinstance(info.context, dict) and "current_stock" in info.context:
            current = info.context["current_stock"]
            if not isinstance(current, StockResponse):
                raise ValueError("current_stock must be a validated StockResponse")
            changes = self.model_dump(exclude_unset=True, exclude={"expected_version"})
            candidate = current.model_dump()
            if "quantity_type" in fields and self.quantity_type != current.quantity_type:
                required = {"quantity", "unit_code"} if self.quantity_type == "count" else {"remaining_level"}
                if not required <= fields:
                    raise ValueError("changing quantity_type requires all new quantity fields")
                inactive = {"remaining_level"} if self.quantity_type == "count" else {"quantity", "unit_code"}
                candidate.update(dict.fromkeys(inactive))
            candidate.update(changes)
            StockResponse.model_validate(candidate)
        return self
