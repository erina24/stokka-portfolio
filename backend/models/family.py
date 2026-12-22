"""家族の条件の表(DB設計 4-3・4-4・v0.6)。

family_members(家族1人ずつ)・member_dislikes(1人ずつの苦手な物)。
家族の条件の画面と API はひとみさん(#32)。ここでは表だけ作る。
"""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin

# 苦手な物の種類。ingredient=食材(API disliked_ingredients)/flavor=味付け(API disliked_flavors)
DISLIKE_KINDS = ("ingredient", "flavor")


class FamilyMember(TimestampMixin, Base):
    """家族1人ずつ(4-3)。人数は行の数で数える。何人分かは age_groups.portion を足して出す。

    1家庭 1〜10人(数のチェックは API)。nickname は画面で見分けるためだけに使い、食事提案には出さない。
    """

    __tablename__ = "family_members"
    __table_args__ = (
        # 呼び名は空にしない(入れないときは NULL)
        CheckConstraint("nickname IS NULL OR btrim(nickname) <> ''", name="nickname_not_blank"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # 家庭を消したら家族も消える
    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # adult/elementary/preschool/infant(0〜2歳)。使われている区分は消せない
    age_group: Mapped[str] = mapped_column(
        String(20), ForeignKey("age_groups.code", ondelete="RESTRICT"), nullable=False, index=True
    )
    nickname: Mapped[str | None] = mapped_column(String(10))
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))

    household: Mapped["Household"] = relationship(back_populates="family_members")  # noqa: F821
    dislikes: Mapped[list["MemberDislike"]] = relationship(
        back_populates="family_member",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MemberDislike.id",
    )


class MemberDislike(TimestampMixin, Base):
    """1人ずつの苦手な物(4-4)。レシピとは tag_code どうし(コード)だけでくらべる。

    tag_code:候補から本人が選んだときだけ入る。NULL の物は自動ではずさず、AI に渡す参考にだけ使う。
    group_code:どのグループか(食材だけ)。候補から選んだときは food_tags のグループ、自由入力は「+ ここに追加」から入れたときだけ。
    味付けは候補から選ぶだけなので、tag_code が必ず入る。
    アレルギーの列は作らない(MVP は入力なし・注意文を出す)。
    """

    __tablename__ = "member_dislikes"
    __table_args__ = (
        CheckConstraint("kind IN ('ingredient', 'flavor')", name="kind"),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        # グループは食材だけ(food_tags.group_code と同じ決まり)
        CheckConstraint("group_code IS NULL OR kind = 'ingredient'", name="group_only_for_ingredient"),
        # 味付けは候補から選ぶだけ(自由入力なし)なので、tag_code が必ず入る(#99 の決まりと同じ)
        CheckConstraint("kind = 'ingredient' OR tag_code IS NOT NULL", name="flavor_needs_tag"),
        UniqueConstraint("family_member_id", "kind", "name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # UNIQUE の先頭なので、family_member_id だけのインデックスはいらない
    family_member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("family_members.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # 画面に出す文字(自由入力のときは入れた文字のまま)
    name: Mapped[str] = mapped_column(String(20), nullable=False)
    # マスターは使われていると消せない(RESTRICT)。外部キーにはインデックス(講師の指摘③)
    tag_code: Mapped[str | None] = mapped_column(
        String(30), ForeignKey("food_tags.code", ondelete="RESTRICT"), index=True
    )
    group_code: Mapped[str | None] = mapped_column(
        String(30), ForeignKey("food_tag_groups.code", ondelete="RESTRICT"), index=True
    )

    family_member: Mapped[FamilyMember] = relationship(back_populates="dislikes")
