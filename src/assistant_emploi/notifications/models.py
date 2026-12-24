from datetime import date, datetime
from typing import Literal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base


class AbonnementPush(Base):
    """Un abonnement Web Push, par appareil."""

    __tablename__ = "abonnement_push"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String)
    auth: Mapped[str] = mapped_column(String)
    libelle: Mapped[str] = mapped_column(String)
    """Nom de l'appareil, pour le reconnaître (« iPhone »)."""
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    dernier_succes_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DigestEnvoye(Base):
    """Un Digest envoyé : un par jour au plus ; leur nombre alimente le SLO « Digest à l'heure »."""

    __tablename__ = "digest_envoye"

    jour: Mapped[date] = mapped_column(Date, primary_key=True)
    """Le jour (heure de Paris) que le Digest couvre."""
    envoye_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    nb_offres: Mapped[int] = mapped_column(Integer)
    """Les Offres à regarder, citées ou non dans le corps."""
    nb_appareils: Mapped[int] = mapped_column(Integer)
    """Les appareils atteints."""


class PresentationOffre(Base):
    """La première présentation d'une Offre à l'utilisateur, par un Digest ou une Alerte immédiate :
    elle ne revient plus dans un Digest, et le délai « ignorée » court depuis ce moment."""

    __tablename__ = "presentation_offre"

    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"), primary_key=True)
    presentee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    par: Mapped[Literal["digest", "alerte"]] = mapped_column(String(8))
