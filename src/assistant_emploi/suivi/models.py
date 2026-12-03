"""Le cache des Candidatures : une copie reconstructible des `suivi.yaml` du Dépôt emploi.

Le Dépôt l'emporte toujours (ADR 0001) : rien ici n'est écrit autrement que depuis un `suivi.yaml`,
sauf le rattachement à l'Offre canonique, que le fichier ne porte pas.
"""

from datetime import date

from sqlalchemy import Date, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base
from assistant_emploi.suivi.etats import EtatCandidature


class CandidatureEnCache(Base):
    __tablename__ = "candidature"

    dossier: Mapped[str] = mapped_column(String, primary_key=True)
    """Le nom du dossier dans `Candidatures/`, qui identifie la Candidature."""
    offre_id: Mapped[int | None] = mapped_column(ForeignKey("offre_canonique.id"), unique=True)
    """Une Candidature par Offre : la contrainte unique le garantit."""
    etat: Mapped[EtatCandidature] = mapped_column(String)
    entreprise: Mapped[str] = mapped_column(String)
    entreprise_normalisee: Mapped[str] = mapped_column(String, index=True)
    intitule: Mapped[str] = mapped_column(String)
    url: Mapped[str | None] = mapped_column(Text)
    creee_le: Mapped[date | None] = mapped_column(Date)
    """Le jour du premier événement du journal."""
    envoyee_le: Mapped[date | None] = mapped_column(Date)


class CurseurCache(Base):
    """Le dernier commit du Dépôt emploi pris en compte par le cache : une seule ligne."""

    __tablename__ = "curseur_cache_suivi"

    commit: Mapped[str] = mapped_column(String, primary_key=True)
