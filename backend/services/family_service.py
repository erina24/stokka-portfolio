"""家族の条件を読む・保存する(GET・PUT /v1/family・#32・API設計 §5-1)

- 家庭のデータは、かならず household_id でしぼる。ほかの家庭の member_id は 404(要件定義 v0.7:ほかの家庭は 404)
- PUT は「送った家族の一覧で全部置きかえ」:member_id あり=更新/null=新しく足す/送らなかった人=消す
  (消した人は、前の提案の「代わりを食べる人」からも消える。DB の ON DELETE CASCADE・DB設計 v0.6)
- 苦手な物は services/family_dislikes.py で整えてから保存する。ない tag_code などは、まとめて 422 で返す
- 同じ家庭の PUT が同時に来ても順番に処理するように、家庭の行をロックしてから書く
"""

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from core.errors import ApiException
from models import FamilyMember, FoodTag, FoodTagGroup, Household, MealPlan, MemberDislike
from schemas.family import DislikeOut, FamilyPutRequest, FamilyResponse, MemberOut
from services.family_dislikes import FoodTagInfo, normalize_dislikes

VALIDATION_MESSAGE = "入力内容を確認してください"
DISLIKE_ERROR_MESSAGES = {
    "unknown": "登録されている候補を指定してください",
    "kind_mismatch": "食材と味付けの種類が候補と合っていません",
}


def is_family_setup_complete(cooking_time_minutes: int | None, member_count: int) -> bool:
    """はじめての家族の設定が終わったか(GET /v1/me と共通):調理時間があり、家族が1人以上"""
    return cooking_time_minutes is not None and member_count > 0


class FamilyService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _members(self, household_id: int) -> list[FamilyMember]:
        statement = (
            select(FamilyMember)
            .where(FamilyMember.household_id == household_id)
            .order_by(FamilyMember.sort_order, FamilyMember.id)
        )
        return list(self.db.scalars(statement))

    def get_family(self, household_id: int) -> FamilyResponse:
        household = self.db.get(Household, household_id)
        if household is None:
            raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
        members = self._members(household_id)
        return FamilyResponse(
            cooking_time_minutes=household.cooking_time_minutes,
            members=[
                MemberOut(
                    member_id=str(member.id),
                    nickname=member.nickname,
                    age_group=member.age_group,
                    dislikes=[
                        DislikeOut(kind=d.kind, name=d.name, tag_code=d.tag_code, group_code=d.group_code)
                        for d in member.dislikes
                    ],
                )
                for member in members
            ],
            family_setup_complete=is_family_setup_complete(household.cooking_time_minutes, len(members)),
        )

    def _load_tags(self) -> tuple[dict[str, FoodTagInfo], set[str]]:
        tags = {
            code: FoodTagInfo(name=name, kind=kind, group_code=group_code)
            for code, name, kind, group_code in self.db.execute(
                select(FoodTag.code, FoodTag.name, FoodTag.kind, FoodTag.group_code)
            )
        }
        groups = set(self.db.scalars(select(FoodTagGroup.code)))
        return tags, groups

    def put_family(self, household_id: int, request: FamilyPutRequest) -> FamilyResponse:
        try:
            # 同じ家庭の PUT が同時に来たときに、家族がまざらないようにロックする
            household = self.db.scalar(select(Household).where(Household.id == household_id).with_for_update())
            if household is None:
                raise ApiException(404, "ACCOUNT_NOT_INITIALIZED", "はじめての設定がまだです")
            before = self.get_family(household_id)
            existing = {member.id: member for member in self._members(household_id)}

            # ① 苦手な物を整える(ない code はまとめて 422)
            tags, groups = self._load_tags()
            normalized: list[list[DislikeOut]] = []
            details: list[dict] = []
            for m_index, member in enumerate(request.members):
                dislikes, errors = normalize_dislikes(member.dislikes, tags, groups)
                normalized.append(dislikes)
                details += [
                    {
                        "field": f"members[{m_index}].dislikes[{e.index}].{e.field}",
                        "message": DISLIKE_ERROR_MESSAGES[e.reason],
                    }
                    for e in errors
                ]
            if details:
                raise ApiException(422, "VALIDATION_ERROR", VALIDATION_MESSAGE, details)

            # ② member_id が、この家庭の家族か(ほかの家庭・消えた人は 404。存在を教えないため同じ形)
            for member in request.members:
                if member.member_id is not None and int(member.member_id) not in existing:
                    raise ApiException(404, "RESOURCE_NOT_FOUND", "見つかりません")

            # ③ 送らなかった人を消す(苦手な物・代わりの割り当ては DB の CASCADE で消える)
            keep = {int(member.member_id) for member in request.members if member.member_id is not None}
            removed = [member_id for member_id in existing if member_id not in keep]
            if removed:
                self.db.execute(delete(FamilyMember).where(FamilyMember.id.in_(removed)))

            # ④ 更新・追加。苦手な物は、その人の分を全部消してから入れ直す
            #    (UNIQUE(family_member_id, kind, name) にぶつからないよう、消す → flush → 入れる の順)
            rows: list[FamilyMember] = []
            for index, member in enumerate(request.members):
                if member.member_id is None:
                    row = FamilyMember(household_id=household_id)
                    self.db.add(row)
                else:
                    row = existing[int(member.member_id)]
                row.age_group = member.age_group
                row.nickname = member.nickname
                row.sort_order = index
                rows.append(row)
            self.db.flush()
            self.db.execute(delete(MemberDislike).where(MemberDislike.family_member_id.in_([r.id for r in rows])))
            self.db.flush()
            for row, dislikes in zip(rows, normalized):
                for d in dislikes:
                    self.db.add(
                        MemberDislike(
                            family_member_id=row.id,
                            kind=d.kind,
                            name=d.name,
                            tag_code=d.tag_code,
                            group_code=d.group_code,
                        )
                    )
            household.cooking_time_minutes = request.cooking_time_minutes
            self.db.flush()
            # 消した・入れ直した苦手な物を読み直してから返す
            self.db.expire_all()
            result = self.get_family(household_id)
            if result != before:
                # Same family lock/transaction: expired history is retained for
                # completion idempotency. An identical PUT does not expire it.
                self.db.execute(update(MealPlan).where(
                    MealPlan.household_id == household_id,
                    or_(MealPlan.expires_at.is_(None), MealPlan.expires_at > func.clock_timestamp()),
                ).values(expires_at=func.clock_timestamp()).execution_options(synchronize_session=False))
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise
