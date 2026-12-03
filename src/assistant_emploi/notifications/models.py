from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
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
