"""L'Adéquation enregistrée : une ligne par évaluation d'une Offre canonique.

La ligne est écrite après le Pré-tri (`etape = "pre_tri_fait"`), puis complétée par
l'Adéquation complète (`etape = "terminee"`) : un échec entre les deux ne fait pas repayer le
Pré-tri. Les champs JSON ne se lisent pas ici : `assistant_emploi.adequation.pipeline` les rend
typés (`AdequationLue`).
"""

from datetime import datetime
from typing import Any, Literal

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.adequation.score import Verdict
from assistant_emploi.db import Base
from assistant_emploi.texte import Langue

EtapeAdequation = Literal["pre_tri_fait", "terminee"]
"""Où en est l'évaluation : Pré-tri enregistré, Adéquation complète à faire ; ou terminée
(éliminée, ou évaluée en entier)."""

EtapeElimination = Literal["pre_tri", "texte_complet"]
"""La passe dont les Champs de l'Offre ont déclenché un Critère éliminatoire."""


class Adequation(Base):
    __tablename__ = "adequation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"), index=True)
    evaluee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """La date du Pré-tri."""
    terminee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'évaluation s'est terminée, donc quand l'Offre est entrée au Tri : l'arrivée du SLO
    de fraîcheur. Vide avant la fin, et pour les évaluations d'avant #144."""
    etape: Mapped[EtapeAdequation] = mapped_column(String(16))

    # Pré-tri : sur les seules informations résumées (intitulé, entreprise, lieu).
    version_prompt_pre_tri: Mapped[str] = mapped_column(String(32))
    modele_pre_tri: Mapped[str] = mapped_column(String(256))
    estimation: Mapped[int] = mapped_column(Integer)
    """Estimation bon marché du Pré-tri, sur 0–100."""

    champs: Mapped[dict[str, Any]] = mapped_column(JSON)
    """Les Champs de l'Offre auxquels les Critères éliminatoires ont été appliqués en dernier."""
    eliminations: Mapped[list[dict[str, str]]] = mapped_column(JSON)
    etape_elimination: Mapped[EtapeElimination | None] = mapped_column(String(16))
    """Vide si l'Offre n'est pas éliminée."""

    # Adéquation complète : vide tant qu'elle n'est pas faite, et pour une Offre éliminée
    # au Pré-tri.
    version_prompt: Mapped[str | None] = mapped_column(String(32))
    modele: Mapped[str | None] = mapped_column(String(256))
    texte_complet: Mapped[bool | None] = mapped_column(Boolean)
    """Faux si l'Offre a été évaluée sur son seul résumé, faute de texte, ou sur un extrait
    d'alerte (texte partiel)."""
    langue: Mapped[Langue | None] = mapped_column(String(8))
    """La langue détectée par le code dans le texte de l'Offre."""
    criteres: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    verdict: Mapped[Verdict | None] = mapped_column(String(32))
    condition: Mapped[str | None] = mapped_column(Text)
    synthese: Mapped[str | None] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(Float)
    drapeau_incoherence: Mapped[bool | None] = mapped_column(Boolean)
    citations_introuvables: Mapped[list[dict[str, str]] | None] = mapped_column(JSON)
    """Chacune avec sa source : `offre` ou l'identifiant de la Fiche projet citée."""

    alerte_immediate: Mapped[bool] = mapped_column(Boolean)
    """Verdict « postuler » et score au moins égal au seuil de `attentes.yaml`."""
    alerte_envoyee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'Alerte immédiate est partie ; vide tant qu'aucun appareil ne l'a reçue."""
