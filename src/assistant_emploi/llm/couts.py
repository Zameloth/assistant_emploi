from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Engine, Integer, Numeric, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from assistant_emploi.db import Base
from assistant_emploi.horloge import PARIS, Horloge, HorlogeReelle
from assistant_emploi.llm.ports import Appel, Etage

COUT = Numeric(12, 6)
"""Coût en dollars, au micro-dollar près."""


class AppelLLM(Base):
    """Un appel à un modèle : étage, tâche (nom du prompt), version du prompt, modèle et coût."""

    __tablename__ = "appels_llm"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    horodatage: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    jour: Mapped[date] = mapped_column(Date, index=True)
    etage: Mapped[str] = mapped_column(String(32))
    tache: Mapped[str] = mapped_column(String(128))
    version_prompt: Mapped[str] = mapped_column(String(32))
    modele: Mapped[str] = mapped_column(String(256))
    cout: Mapped[Decimal | None] = mapped_column(COUT)
    """Tel que renvoyé par OpenRouter ; vide quand le fournisseur n'en donne pas (rejeu…)."""


@dataclass(frozen=True)
class TotalJournalier:
    jour: date
    etage: Etage
    cout: Decimal
    appels: int
    appels_sans_cout: int = 0
    """Appels dont le coût est inconnu, non comptés dans `cout` (rejeu de cassette…)."""


class JournalCouts:
    """Enregistre le coût de chaque appel LLM dans Postgres, par étage et par tâche.

    Le jour d'un appel est celui d'Europe/Paris. Les méthodes sont synchrones : depuis du code
    asynchrone, les appeler via `asyncio.to_thread`.
    """

    def __init__(self, engine: Engine, horloge: Horloge | None = None):
        self._engine = engine
        self._horloge = horloge or HorlogeReelle()

    def enregistrer(self, appel: Appel, cout: Decimal | None) -> None:
        instant = self._horloge.maintenant()
        with Session(self._engine) as session, session.begin():
            session.add(
                AppelLLM(
                    horodatage=instant,
                    jour=instant.astimezone(PARIS).date(),
                    etage=str(appel.etage),
                    tache=appel.tache,
                    version_prompt=appel.version_prompt,
                    modele=appel.modele,
                    cout=cout,
                )
            )

    def totaux_par_etage_et_jour(self) -> list[TotalJournalier]:
        requete = (
            select(
                AppelLLM.jour,
                AppelLLM.etage,
                func.coalesce(func.sum(AppelLLM.cout), Decimal(0), type_=COUT),
                func.count(),
                func.count() - func.count(AppelLLM.cout),
            )
            .group_by(AppelLLM.jour, AppelLLM.etage)
            .order_by(AppelLLM.jour, AppelLLM.etage)
        )
        with Session(self._engine) as session:
            return [
                TotalJournalier(jour, Etage(etage), Decimal(cout or 0), appels, sans_cout)
                for jour, etage, cout, appels, sans_cout in session.execute(requete)
            ]
