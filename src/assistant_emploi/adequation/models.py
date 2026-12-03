"""L'Adéquation enregistrée : une ligne par évaluation d'une Offre canonique.

Les champs JSON ne se lisent pas ici : `assistant_emploi.adequation.pipeline` les rend typés
(`AdequationLue`).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base


class Adequation(Base):
    __tablename__ = "adequation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"), index=True)
    evaluee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # Pré-tri : sur les seules informations résumées (intitulé, entreprise, lieu).
    version_prompt_pre_tri: Mapped[str] = mapped_column(String(32))
    modele_pre_tri: Mapped[str] = mapped_column(String(256))
    estimation: Mapped[int] = mapped_column(Integer)
    """Estimation bon marché du Pré-tri, sur 0–100."""

    champs: Mapped[dict[str, Any]] = mapped_column(JSON)
    """Les Champs de l'Offre auxquels les Critères éliminatoires ont été appliqués en dernier."""
    eliminations: Mapped[list[dict[str, str]]] = mapped_column(JSON)
    eliminee: Mapped[bool] = mapped_column(Boolean)

    # Adéquation complète : vide pour une Offre éliminée au Pré-tri.
    version_prompt: Mapped[str | None] = mapped_column(String(32))
    modele: Mapped[str | None] = mapped_column(String(256))
    texte_complet: Mapped[bool | None] = mapped_column(Boolean)
    """Faux si l'Offre a été évaluée sur son seul résumé, faute de texte complet."""
    criteres: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    verdict: Mapped[str | None] = mapped_column(String(32))
    condition: Mapped[str | None] = mapped_column(Text)
    synthese: Mapped[str | None] = mapped_column(Text)
    langue: Mapped[str | None] = mapped_column(String(8))
    score: Mapped[float | None] = mapped_column(Float)
    drapeau_incoherence: Mapped[bool | None] = mapped_column(Boolean)
    citations_introuvables: Mapped[list[dict[str, str]] | None] = mapped_column(JSON)
    """Chacune avec sa source : `offre` ou l'identifiant de la Fiche projet citée."""
    nb_citations_introuvables: Mapped[int | None] = mapped_column(Integer)

    alerte_immediate: Mapped[bool] = mapped_column(Boolean)
    """Verdict « postuler » et score au moins égal au seuil de `attentes.yaml`."""
