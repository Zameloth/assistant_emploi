"""Calibrations du juge G-Eval sur les Comparaisons à l'aveugle (#72).

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "calibration_g_eval",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("prompt", sa.String(length=16), nullable=False),
        sa.Column("modele", sa.String(), nullable=False),
        sa.Column("effort", sa.String(length=16), nullable=False),
        sa.Column("empreinte", sa.String(length=64), nullable=False),
        sa.Column("comparaisons", sa.Integer(), nullable=False),
        sa.Column("accords", sa.Integer(), nullable=False),
        sa.Column("calibree_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calibration_g_eval")),
    )


def downgrade() -> None:
    op.drop_table("calibration_g_eval")
