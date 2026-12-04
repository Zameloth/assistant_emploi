"""Les Labels du live set : le jugement de Théo sur une Offre, donné en la triant.

Biaisé par ce que l'assistant a laissé passer, le live set sert à repérer une dérive, pas à
mesurer (GLOSSARY.md). Le golden set, lui, vit dans le Dépôt emploi.
"""

from datetime import datetime
from typing import Literal

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base

ValeurLabel = Literal["go", "no_go"]


class Label(Base):
    """Un Label par Offre : le dernier geste de Théo l'emporte."""

    __tablename__ = "label"

    id: Mapped[int] = mapped_column(primary_key=True)
    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"), unique=True)
    valeur: Mapped[ValeurLabel] = mapped_column(String(8))
    motif: Mapped[str | None] = mapped_column(Text)
    adequation_id: Mapped[int | None] = mapped_column(ForeignKey("adequation.id"))
    """L'Adéquation que Théo avait sous les yeux : à comparer au Label pour voir une dérive."""
    donne_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
