"""Le Dossier de candidature en base : l'état de sa génération, ses horodatages (SLO), ses
rapports de vérification (déterministe et Passe de vérification), et les modifications de
fichiers de contenu que l'agent propose.

Les brouillons eux-mêmes vivent dans le Dépôt emploi (non commités) ; les champs JSON ne se
lisent pas ici : `assistant_emploi.redaction.dossier` les rend typés.
"""

from datetime import datetime
from typing import Any, Literal

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base

StatutGeneration = Literal["en_attente", "pret_a_relire", "echec"]
"""`en_attente` : « Je postule » est enregistré, la génération reste à faire ; `echec` : elle a
échoué après l'appel au LLM, sa cause est dans `erreur`."""

StatutModification = Literal["proposee", "acceptee", "refusee"]


class DossierEnBase(Base):
    """Le Dossier de candidature d'une Candidature, une ligne par dossier de `Candidatures/`."""

    __tablename__ = "dossier_candidature"

    dossier: Mapped[str] = mapped_column(String, primary_key=True)
    """Le nom du dossier de la Candidature (`<Entreprise>_<date>`)."""
    offre_id: Mapped[int | None] = mapped_column(ForeignKey("offre_canonique.id"))
    statut: Mapped[StatutGeneration] = mapped_column(String(16))
    je_postule_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """L'instant de « Je postule » : le départ du SLO de génération du Dossier."""
    pret_a_relire_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """L'instant où le Dossier est prêt à relire : l'arrivée du SLO."""
    langue: Mapped[str | None] = mapped_column(String(8))
    variante_cv: Mapped[str | None] = mapped_column(String)
    """Le chemin du brouillon de la Variante CV dans le Dépôt emploi."""
    lettre: Mapped[str | None] = mapped_column(String)
    premier_jet: Mapped[dict[str, str | None] | None] = mapped_column(JSON)
    """`\\motivation`, `\\cvaccroche` et `\\jobtitle` tels que l'agent les a écrits, avant
    toute édition : la référence de la distance d'édition (#14)."""
    trace: Mapped[str | None] = mapped_column(String(32))
    """L'identifiant de la trace Langfuse du run de rédaction, s'il a été exporté."""
    erreur: Mapped[str | None] = mapped_column(Text)
    """La cause d'un échec de la génération."""
    reprises: Mapped[int] = mapped_column(Integer, default=0)
    """Les reprises déjà faites après une erreur transitoire du fournisseur."""
    rapport: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Le `RapportVerification` des vérifications déterministes."""
    passe: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Le `RapportPasse` de la dernière Passe de vérification réussie."""
    erreur_passe: Mapped[str | None] = mapped_column(Text)
    """La cause du dernier échec de la Passe de vérification ; vide après une passe réussie."""
    empreinte_passe: Mapped[str | None] = mapped_column(String(64))
    """L'empreinte des brouillons que `passe` a vérifiés (`empreinte_des_brouillons`)."""
    justifications: Mapped[dict[str, str] | None] = mapped_column(JSON)
    citations: Mapped[list[dict[str, str]] | None] = mapped_column(JSON)
    version_prompt: Mapped[str | None] = mapped_column(String(32))
    modele: Mapped[str | None] = mapped_column(String(256))


class ModificationDeContenu(Base):
    """Une modification d'un fichier de contenu du CV proposée par l'agent : jamais écrite dans
    le Dépôt emploi sans l'accord de Théo, présentée à part avec son diff (#8)."""

    __tablename__ = "modification_de_contenu"
    __table_args__ = (Index("ix_modification_de_contenu_dossier", "dossier"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(ForeignKey("dossier_candidature.dossier"))
    fichier: Mapped[str] = mapped_column(String)
    """Le fichier de contenu visé, par exemple `cv/fr_content.tex`."""
    avant: Mapped[str] = mapped_column(Text)
    apres: Mapped[str] = mapped_column(Text)
    diff: Mapped[str | None] = mapped_column(Text)
    """Le diff unifié ; vide si `avant` ne figure pas mot pour mot dans le fichier."""
    justification: Mapped[str] = mapped_column(Text)
    statut: Mapped[StatutModification] = mapped_column(String(16), default="proposee")
    proposee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
