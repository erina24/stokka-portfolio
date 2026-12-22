"""app_settings(あとから変える数字・マスター)DB設計 4-10d。

プランによらない数字(お試しの日数・予約の分数 など)を1か所に持つ。変えるときは UPDATE だけでよい。
"""

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class AppSetting(TimestampMixin, Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(String(100))
