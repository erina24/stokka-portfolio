"""users(ログインする人)DB設計 4-2。パスワードは持たない(Firebase が管理する)。"""

from sqlalchemy import BigInteger, ForeignKey, Identity, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # Firebase Authentication のユーザー ID。UNIQUE なので、同じ人が2回来ても家庭は増えない
    firebase_uid: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    # 家庭を消したら、その家庭の users もいっしょに消える
    household_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("households.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # 表示用。正しい値は Firebase 側にある
    email: Mapped[str | None] = mapped_column(String(255))

    household: Mapped["Household"] = relationship(back_populates="users")  # noqa: F821
