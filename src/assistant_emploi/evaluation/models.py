"""Les Labels du live set : le jugement de l'utilisateur sur une Offre, donné en la triant.

Biaisé par ce que l'assistant a laissé passer, le live set sert à repérer une dérive, pas à
mesurer (GLOSSARY.md). Le golden set, lui, vit dans le Dépôt emploi.
"""

from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base
from assistant_emploi.depot.fichiers import NomCritereEliminatoire

ValeurLabel = Literal["go", "no_go"]
OrigineGolden = Literal["candidature", "alerte", "tirage"]

ORIGINES_A_L_AVEUGLE: tuple[OrigineGolden, ...] = ("alerte", "tirage")
"""Les origines du golden set dont l'Offre est montrée au Tri sans Adéquation jusqu'au Label, ou
jusqu'à sa sortie du golden set."""

MotifNoGo = NomCritereEliminatoire | Literal["autre"]
"""Comme pour le golden set : un Critère éliminatoire, ou « autre » précisé par une note."""


class Label(Base):
    """Un Label par Offre : le dernier geste de l'utilisateur l'emporte."""

    __tablename__ = "label"

    id: Mapped[int] = mapped_column(primary_key=True)
    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"), unique=True)
    valeur: Mapped[ValeurLabel] = mapped_column(String(8))
    motif: Mapped[MotifNoGo | None] = mapped_column(String(16))
    """Pour un no-go seulement, et facultatif."""
    note: Mapped[str | None] = mapped_column(Text)
    """La précision libre de l'utilisateur."""
    adequation_id: Mapped[int | None] = mapped_column(ForeignKey("adequation.id"))
    """L'Adéquation que l'utilisateur avait sous les yeux : à comparer au Label pour voir une
    dérive."""
    donne_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OffreGolden(Base):
    """Une Offre à labelliser à l'aveugle pour le golden set, avec son identifiant dans
    `evaluation/golden_set/` du Dépôt emploi, où son Label est écrit. Tant que ce fichier
    n'existe pas, l'Offre est dans la pile de l'onglet Labels, sauf si elle est sortie du golden
    set (`sortie_le`)."""

    __tablename__ = "offre_golden"

    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"), primary_key=True)
    id_golden: Mapped[str] = mapped_column(String(128), unique=True)
    ajoutee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    origine: Mapped[OrigineGolden] = mapped_column(String(16), server_default="candidature")
    """`candidature` : l'`annonce.md` d'une Candidature passée ; `alerte` : une Offre d'alerte
    tirée au sort, labellisée à l'aveugle depuis le Tri (#87) ; `tirage` : une Offre de tirage à
    l'aveugle, déjà évaluée, tirée au sort par la commande ponctuelle parmi celles que l'utilisateur
    n'a jamais vues (#103), traitée à l'aveugle comme une Offre d'alerte mais hors de la cible des
    45 et sans notification."""
    source: Mapped[str | None] = mapped_column(String)
    """La Source de l'Offre d'alerte au tirage (plafond par Source et par jour) ; vide sinon."""
    tiree_le_jour: Mapped[date | None] = mapped_column(Date)
    """Le jour du tirage, d'après l'horloge ; vide pour une Offre d'une Candidature passée."""
    devoilee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand son Label du golden set a été donné, ou quand elle en est sortie : jusque-là, une Offre
    à l'aveugle cache au Tri son score, son Verdict et tout ce qui les trahit."""
    sortie_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand l'utilisateur l'a sortie du golden set sans Label, faute de texte (« Texte
    indisponible », #150). La ligne reste : l'Offre a été présentée à l'aveugle, ce qui décide
    encore de son délai « ignorée », de ses notifications et du plafond de tirage de ce jour-là."""


class LabelCoherence(Base):
    """Le Label donné une seconde fois, à l'aveugle, à une Offre du golden set : il ne remplace
    pas le Label du golden set, il sert à mesurer l'accord de l'utilisateur avec lui-même."""

    __tablename__ = "label_coherence"

    __table_args__ = (CheckConstraint("valeur IN ('go', 'no_go')", name="valeur"),)

    id_golden: Mapped[str] = mapped_column(ForeignKey("offre_golden.id_golden"), primary_key=True)
    valeur: Mapped[ValeurLabel] = mapped_column(String(8))
    donne_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Comparaison(Base):
    """Une Comparaison à l'aveugle préparée (#71) : une Offre go du golden set, rédigée par deux
    versions de l'assistant. Tant que `choisie_le` est vide, elle attend le choix de
    l'utilisateur ; le choix lui-même est écrit dans le Dépôt emploi."""

    __tablename__ = "comparaison"

    __table_args__ = (
        UniqueConstraint("serie", "id_golden", name="uq_comparaison_serie_id_golden"),
        CheckConstraint("nouvelle_en IN ('a', 'b')", name="nouvelle_en"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    serie: Mapped[str] = mapped_column(String(64))
    """Les Comparaisons préparées ensemble, entre les deux mêmes versions."""
    prevues: Mapped[int]
    """Les Comparaisons prévues dans la série, même celles dont la rédaction a échoué."""
    id_golden: Mapped[str] = mapped_column(String(128))
    entreprise: Mapped[str] = mapped_column(String)
    intitule: Mapped[str] = mapped_column(String)
    lieu: Mapped[str] = mapped_column(String)
    texte: Mapped[str] = mapped_column(Text)
    ancienne: Mapped[dict[str, Any]] = mapped_column(JSON)
    """Une `VersionComparee` : prompt, modèle, effort, et ce qu'elle a rédigé."""
    nouvelle: Mapped[dict[str, Any]] = mapped_column(JSON)
    nouvelle_en: Mapped[Literal["a", "b"]] = mapped_column(String(1))
    """La place de la nouvelle version, tirée au sort à la préparation : recharger la page ne
    change pas l'ordre."""
    preparee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    choisie_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CalibrationGEval(Base):
    """L'accord d'une version du juge G-Eval avec les Comparaisons à l'aveugle (#72). La dernière
    calibration de la même version (prompt, modèle, effort, `CLAUDE.md`) dit si le juge peut
    servir de pré-filtre."""

    __tablename__ = "calibration_g_eval"

    id: Mapped[int] = mapped_column(primary_key=True)
    prompt: Mapped[str] = mapped_column(String(16))
    modele: Mapped[str] = mapped_column(String)
    effort: Mapped[str] = mapped_column(String(16))
    empreinte: Mapped[str] = mapped_column(String(64))
    """SHA-256 des instructions rendues : un interdit ajouté au `CLAUDE.md` périme l'accord."""
    comparaisons: Mapped[int]
    """Les Comparaisons à l'aveugle que le juge a rejouées."""
    accords: Mapped[int]
    """Celles où il a fait le choix de l'utilisateur ; une sortie invalide n'en est pas un."""
    calibree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
