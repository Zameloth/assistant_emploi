"""Journal des appels LLM : effort de raisonnement et tokens consommés, dont le cache (#104).

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TOKENS = (
    "tokens_entree",
    "tokens_sortie",
    "tokens_raisonnement",
    "tokens_cache_lus",
    "tokens_cache_ecrits",
)


def upgrade() -> None:
    with op.batch_alter_table("appels_llm") as lot:
        lot.add_column(sa.Column("effort", sa.String(16)))
        for colonne in _TOKENS:
            lot.add_column(sa.Column(colonne, sa.Integer()))


def downgrade() -> None:
    with op.batch_alter_table("appels_llm") as lot:
        for colonne in reversed(_TOKENS):
            lot.drop_column(colonne)
        lot.drop_column("effort")
