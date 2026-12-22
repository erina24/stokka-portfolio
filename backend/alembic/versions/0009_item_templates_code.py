"""ひな形に目印のコード(item_templates.code)を足す(DB設計 v0.5)

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-29

11/29 ひとみの相談(初めに入れるデータの入れ方 #33・#42)の②:
seed スクリプトを何回動かしても同じになるように、ひな形を「名前」ではなくコードで見分ける。
名前はあとで変わることがあるので、レシピ(recipes.code)と同じ形にする。

- code は UNIQUE。seed は code が同じ行を上書きする(id は変えない。在庫の item_template_id がずれないように)
- 今は NULL 可にした。ひな形の中身はまだ入っていないが、ほかのブランチのテストなどで
  code なしのひな形を作っていても壊れないようにするため。seed で入れる行には必ず code を入れる
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("item_templates", sa.Column("code", sa.String(50), nullable=True))
    # UNIQUE なのでインデックスは自動でできる。NULL は何行あってもよい
    op.create_unique_constraint(op.f("uq_item_templates_code"), "item_templates", ["code"])


def downgrade() -> None:
    op.drop_constraint(op.f("uq_item_templates_code"), "item_templates", type_="unique")
    op.drop_column("item_templates", "code")
