from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import Date, DateTime, Engine, Float, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from assistant_emploi.db import Base
from assistant_emploi.llm.ports import Etage

PARIS = ZoneInfo("Europe/Paris")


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
    cout: Mapped[float | None] = mapped_column(Float)
    """En dollars, tel que renvoyé par OpenRouter ; vide quand le fournisseur n'en donne pas."""


@dataclass(frozen=True)
class TotalJournalier:
    jour: date
    etage: Etage
    cout: float
    appels: int


def _maintenant() -> datetime:
    return datetime.now(UTC)


class JournalCouts:
    """Enregistre le coût de chaque appel LLM dans Postgres, par étage et par tâche.

    Le jour d'un appel est celui d'Europe/Paris.
    """

    def __init__(self, engine: Engine, maintenant: Callable[[], datetime] = _maintenant):
        self._engine = engine
        self._maintenant = maintenant

    def enregistrer(
        self, *, etage: Etage, tache: str, version_prompt: str, modele: str, cout: float | None
    ) -> None:
        instant = self._maintenant()
        with Session(self._engine) as session, session.begin():
            session.add(
                AppelLLM(
                    horodatage=instant,
                    jour=instant.astimezone(PARIS).date(),
                    etage=str(etage),
                    tache=tache,
                    version_prompt=version_prompt,
                    modele=modele,
                    cout=cout,
                )
            )

    def totaux_par_etage_et_jour(self) -> list[TotalJournalier]:
        requete = (
            select(
                AppelLLM.jour,
                AppelLLM.etage,
                func.coalesce(func.sum(AppelLLM.cout), 0.0),
                func.count(),
            )
            .group_by(AppelLLM.jour, AppelLLM.etage)
            .order_by(AppelLLM.jour, AppelLLM.etage)
        )
        with Session(self._engine) as session:
            return [
                TotalJournalier(jour=jour, etage=Etage(etage), cout=cout or 0.0, appels=appels)
                for jour, etage, cout, appels in session.execute(requete)
            ]
