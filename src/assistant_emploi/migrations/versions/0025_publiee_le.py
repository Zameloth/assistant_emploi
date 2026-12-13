"""La date de publication que la Source annonce, sur chaque Apparition (#89).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.add_column(sa.Column("publiee_le", sa.Date()))


def downgrade() -> None:
    with op.batch_alter_table("apparition") as lot:
        lot.drop_column("publiee_le")
