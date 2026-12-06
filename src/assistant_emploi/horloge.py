"""Port `Horloge` : temps réel (Europe/Paris) ou horloge réglable pour les tests."""

from datetime import UTC, date, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def en_utc(moment: datetime) -> datetime:
    """Un instant relu de SQLite, sans fuseau, est de l'UTC (`DateTime(timezone=True)` y perd son
    fuseau) ; Postgres le rend déjà avec."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class Horloge(Protocol):
    def maintenant(self) -> datetime: ...

    def aujourd_hui(self) -> date: ...


class HorlogeReelle:
    def maintenant(self) -> datetime:
        return datetime.now(PARIS)

    def aujourd_hui(self) -> date:
        return self.maintenant().date()


class HorlogeReglable:
    def __init__(self, instant: datetime) -> None:
        self._instant = self._verifier(instant)

    @staticmethod
    def _verifier(instant: datetime) -> datetime:
        if instant.tzinfo is None:
            raise ValueError("L'horloge réglable exige une date avec fuseau horaire.")
        return instant.astimezone(PARIS)

    def maintenant(self) -> datetime:
        return self._instant

    def aujourd_hui(self) -> date:
        return self._instant.date()

    def avancer(self, duree: timedelta) -> None:
        self._instant = (self._instant + duree).astimezone(PARIS)

    def regler(self, instant: datetime) -> None:
        self._instant = self._verifier(instant)
