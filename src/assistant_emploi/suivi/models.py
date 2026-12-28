"""Le cache des Candidatures : une copie reconstructible des `suivi.yaml` du Dépôt emploi.

Le Dépôt l'emporte toujours (ADR 0001) : rien ici n'est écrit autrement que depuis un `suivi.yaml`,
sauf le rattachement à l'Offre canonique, que le fichier ne porte pas.
"""

from datetime import date, datetime
from typing import Literal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base
from assistant_emploi.depot.fichiers import TypeEntretien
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
    source_envoi: Mapped[str | None] = mapped_column(String)
    """La Source de l'Envoi, « inconnue » pour une Candidature passée ; `None` avant l'Envoi."""
    importee: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    """Le `suivi.yaml` porte le drapeau `importee` : une Candidature passée."""


class CurseurCache(Base):
    """Le dernier commit du Dépôt emploi pris en compte par le cache : une seule ligne."""

    __tablename__ = "curseur_cache_suivi"

    commit: Mapped[str] = mapped_column(String, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    """La `VERSION_CACHE` du code qui a rempli le cache ; 1 pour un code d'avant cette colonne."""


TypeSuggestion = Literal[
    "relance",
    "sans_reponse",
    "abandon",
    "entretien",
    "refus",
    "reponse",
    "accuse_reception",
    "profil_transmis",
    "reouverture",
    "relance_detectee",
    "envoi_detecte",
]
"""Les quatre premières viennent des délais ; les autres d'un email relevé (`message_id`) :
`reouverture` est un Entretien proposé par email sur une Candidature « sans réponse »,
`relance_detectee` et `envoi_detecte` viennent des Envoyés."""
StatutSuggestion = Literal["en_attente", "confirmee", "ecartee", "caduque"]
"""`caduque` : la Candidature a changé d'état, la suggestion ne vaut plus."""


class SuggestionEnBase(Base):
    """Une suggestion de l'assistant, que l'utilisateur confirme ou écarte dans « À confirmer ».

    Stockée en base seulement : une confirmation s'écrit dans le Dépôt emploi, une suggestion
    écartée n'y laisse rien. `dossier` n'est pas une clé étrangère : le cache des Candidatures
    se reconstruit en entier, et les suggestions lui survivent.
    """

    __tablename__ = "suggestion"
    __table_args__ = (Index("ix_suggestion_dossier_type", "dossier", "type"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(String)
    type: Mapped[TypeSuggestion] = mapped_column(String)
    statut: Mapped[StatutSuggestion] = mapped_column(String, default="en_attente")
    creee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    traitee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    date_entretien: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Pour un Entretien : la date proposée, puis celle que l'utilisateur a saisie."""
    type_entretien: Mapped[TypeEntretien | None] = mapped_column(String)
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("message_releve.id", ondelete="SET NULL"), index=True
    )
    """L'email relevé d'où vient la suggestion ; la suggestion en garde l'extrait ci-dessous, qui
    survit à la purge du message."""
    email_objet: Mapped[str | None] = mapped_column(Text)
    email_expediteur: Mapped[str | None] = mapped_column(String)
    email_recu_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


DecisionTri = Literal["plus_tard", "ecartee", "postulee", "ignoree"]
"""Où en est une Offre de la pile de Tri : « Je vois plus tard », « Pas intéressé »,
« Je postule », ou laissée sans décision au-delà du délai d'`attentes.yaml` (`ignoree`)."""


class OffreTriee(Base):
    """Le sort d'une Offre dans le Tri ; une Offre sans ligne n'a encore rien de décidé."""

    __tablename__ = "offre_triee"

    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"), primary_key=True)
    decision: Mapped[DecisionTri] = mapped_column(String)
    decidee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
