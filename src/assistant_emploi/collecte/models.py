from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from assistant_emploi.db import Base


class OffreCanonique(Base):
    """Une Offre, une seule fois, quel que soit le nombre de Sources qui la montrent."""

    __tablename__ = "offre_canonique"

    id: Mapped[int] = mapped_column(primary_key=True)
    entreprise: Mapped[str] = mapped_column(String)
    titre: Mapped[str] = mapped_column(String)
    ville: Mapped[str] = mapped_column(String, default="")
    # `ats:slug:id`, quand l'Offre a été vue sur un ATS supporté.
    cle_ats: Mapped[str | None] = mapped_column(String, unique=True)
    creee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    derniere_vue_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    apparitions: Mapped[list["Apparition"]] = relationship(
        back_populates="offre", order_by="Apparition.id"
    )


class Apparition(Base):
    """La présence d'une Offre canonique sur une Source donnée."""

    __tablename__ = "apparition"
    __table_args__ = (
        Index("ix_apparition_cle_source", "cle_source"),
        Index("ix_apparition_url_normalisee", "url_normalisee"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    offre_id: Mapped[int] = mapped_column(ForeignKey("offre_canonique.id"))
    source: Mapped[str] = mapped_column(String)
    # `linkedin:<id>`, `indeed:<jk>`… quand la Source fournit un ID.
    cle_source: Mapped[str | None] = mapped_column(String)
    url: Mapped[str | None] = mapped_column(Text)
    # URL sans fragment ni paramètres de suivi, pour reconnaître une URL déjà vue.
    url_normalisee: Mapped[str | None] = mapped_column(String)
    texte: Mapped[str | None] = mapped_column(Text)
    vue_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    offre: Mapped[OffreCanonique] = relationship(back_populates="apparitions")
