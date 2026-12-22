"""家族の苦手な物を、保存できる形に整える(#32・DB は見ない)

- 候補から選んだ物(tag_code あり):名前・グループは food_tags の物を使う(送られた名前・グループは使わない)
- 自由入力(tag_code なし):送られた名前のまま。グループは「＋ ここに追加」から入れたときだけ
- ない tag_code・ない group_code・種類のちがう tag_code は、まとめて 422 にするためにエラーの一覧で返す
- 同じ物(種類と名前が同じ)が2つあれば1つにまとめる(DB の UNIQUE(family_member_id, kind, name) と同じ)。
  候補から選んだ物と自由入力が同じ名前なら、候補から選んだ物を残す
"""

from dataclasses import dataclass

from schemas.family import DislikeIn, DislikeOut


@dataclass(frozen=True)
class FoodTagInfo:
    name: str
    kind: str
    group_code: str | None


@dataclass(frozen=True)
class DislikeError:
    index: int
    field: str
    reason: str


def normalize_dislikes(
    dislikes: list[DislikeIn],
    tags: dict[str, FoodTagInfo],
    groups: set[str],
) -> tuple[list[DislikeOut], list[DislikeError]]:
    """tags=food_tags(code → 名前・種類・グループ)、groups=food_tag_groups の code"""
    result: list[DislikeOut] = []
    errors: list[DislikeError] = []
    seen: dict[tuple[str, str], DislikeOut] = {}
    for index, item in enumerate(dislikes):
        if item.tag_code is not None:
            tag = tags.get(item.tag_code)
            if tag is None:
                errors.append(DislikeError(index, "tag_code", "unknown"))
                continue
            if tag.kind != item.kind:
                errors.append(DislikeError(index, "tag_code", "kind_mismatch"))
                continue
            out = DislikeOut(kind=item.kind, name=tag.name, tag_code=item.tag_code, group_code=tag.group_code)
        else:
            if item.group_code is not None and item.group_code not in groups:
                errors.append(DislikeError(index, "group_code", "unknown"))
                continue
            out = DislikeOut(kind=item.kind, name=item.name, tag_code=None, group_code=item.group_code)
        key = (out.kind, out.name)
        if key in seen:
            # 同じ名前が2つ:候補から選んだ方(tag_code あり)を残す。自動でよけられるのは tag_code がある物だけのため
            if out.tag_code is not None and seen[key].tag_code is None:
                result[result.index(seen[key])] = out
                seen[key] = out
            continue
        seen[key] = out
        result.append(out)
    return result, errors
