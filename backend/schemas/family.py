"""家族の条件の API の入出力(GET・PUT /v1/family・#32)

- 形のチェックだけをする(DB は見ない)。food_tags にある code かどうか、同じ物が2つあるかは、
  services/family_dislikes.py で確かめる
- 決まりの出どころ:API設計 §5-1・§5-2/画面設計 UI-004/11/29 ゆり・ひとみの合意(dislikes の形と 422)
"""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# fullmatch で使う(re.match と「$」だと、最後の改行「401\n」も通ってしまうため・#99 ゆりさんの指摘)
CODE_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,29}")
MEMBER_ID_PATTERN = re.compile(r"[1-9][0-9]{0,18}")
# family_members.id は bigint。これより大きい数は DB でエラーになるので、入力で止める
BIGINT_MAX = 2**63 - 1
MAX_MEMBERS = 10
MAX_DISLIKES_PER_MEMBER = 50

AgeGroup = Literal["adult", "elementary", "preschool", "infant"]
DislikeKind = Literal["ingredient", "flavor"]


def _check_code(value: str | None) -> str | None:
    if value is not None and not CODE_PATTERN.fullmatch(value):
        raise ValueError("code must be lowercase letters, digits and underscores")
    return value


class DislikeIn(BaseModel):
    """苦手な物1つ。候補から選んだら tag_code あり、自由入力なら tag_code は null"""

    model_config = ConfigDict(extra="forbid")

    kind: DislikeKind
    name: Annotated[str, Field(min_length=1, max_length=20)]
    tag_code: str | None = None
    # グループの中の「＋ ここに追加」から入れた自由入力だけ。グループの外の自由入力は null
    group_code: str | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not consist only of whitespace")
        return value

    @field_validator("tag_code", "group_code")
    @classmethod
    def validate_code(cls, value: str | None) -> str | None:
        return _check_code(value)

    @model_validator(mode="after")
    def validate_flavor(self) -> "DislikeIn":
        # 味付けは3つの候補から選ぶだけ:tag_code は必ず入れて、グループは持たない(DB の CHECK と同じ)
        if self.kind == "flavor":
            if self.tag_code is None:
                raise ValueError("flavor requires tag_code")
            if self.group_code is not None:
                raise ValueError("flavor must not have group_code")
        return self


class MemberIn(BaseModel):
    """家族1人。member_id がある=更新、null=新しく足す"""

    model_config = ConfigDict(extra="forbid")

    member_id: str | None = None
    nickname: Annotated[str, Field(max_length=10)] | None = None
    age_group: AgeGroup
    dislikes: Annotated[list[DislikeIn], Field(max_length=MAX_DISLIKES_PER_MEMBER)] = []

    @field_validator("member_id")
    @classmethod
    def validate_member_id(cls, value: str | None) -> str | None:
        if value is not None and (not MEMBER_ID_PATTERN.fullmatch(value) or int(value) > BIGINT_MAX):
            raise ValueError("member_id must be a positive integer string within bigint")
        return value

    @field_validator("nickname")
    @classmethod
    def blank_nickname_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class FamilyPutRequest(BaseModel):
    """PUT /v1/family:家族全員を送る。送らなかった人は家族からはずす"""

    model_config = ConfigDict(extra="forbid")

    cooking_time_minutes: Literal[10, 20, 30]
    members: Annotated[list[MemberIn], Field(min_length=1, max_length=MAX_MEMBERS)]

    @model_validator(mode="after")
    def validate_member_ids_unique(self) -> "FamilyPutRequest":
        ids = [member.member_id for member in self.members if member.member_id is not None]
        if len(ids) != len(set(ids)):
            raise ValueError("member_id must not be repeated")
        return self


class DislikeOut(BaseModel):
    kind: DislikeKind
    name: str
    tag_code: str | None
    group_code: str | None


class MemberOut(BaseModel):
    member_id: str
    nickname: str | None
    age_group: AgeGroup
    dislikes: list[DislikeOut]


class FamilyResponse(BaseModel):
    """GET・PUT の 200。家族がまだいないときは cooking_time_minutes=null・members=[]"""

    cooking_time_minutes: Literal[10, 20, 30] | None
    members: list[MemberOut]
    family_setup_complete: bool
