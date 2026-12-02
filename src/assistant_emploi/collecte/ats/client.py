"""Client HTTP des ATS : réponse minimale et client factice qui rejoue des réponses enregistrées."""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from assistant_emploi.collecte.ats.modele import LimiteDeDebit


@dataclass(frozen=True)
class Reponse:
    statut: int
    corps: Any = None  # JSON décodé
    entetes: Mapping[str, str] = field(default_factory=dict)


class Client(Protocol):
    def get(self, ats: str, url: str) -> Reponse:
        """GET d'une URL de l'ATS `ats` (le nom sert à espacer les appels par ATS)."""
        ...


class ClientEnregistre:
    """Adaptateur factice : rejoue des réponses enregistrées par URL, jamais de réseau."""

    def __init__(self, reponses: Mapping[str, Reponse]) -> None:
        self._reponses = dict(reponses)
        self.appels: list[str] = []

    def get(self, ats: str, url: str) -> Reponse:
        self.appels.append(url)
        try:
            return self._reponses[url]
        except KeyError:
            raise LookupError(f"aucune réponse enregistrée pour {url}") from None


class Transport(Protocol):
    def get(self, url: str) -> Reponse: ...


# Workable bloque après une centaine d'appels rapprochés ; les autres ATS tolèrent environ 3/s.
INTERVALLES_PAR_DEFAUT = {"workable": 1.0}


class ClientRegule:
    """Espace les appels par ATS (chaque ATS a son rythme) autour d'un transport HTTP.

    Workable bloque après une centaine d'appels rapprochés : son intervalle est plus long.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        intervalles: Mapping[str, float] | None = None,
        intervalle_defaut: float = 0.35,
        tentatives: int = 5,
        delai_initial: float = 1.0,
        dormir: Callable[[float], None] = time.sleep,
        maintenant: Callable[[], float] = time.monotonic,
    ) -> None:
        self._transport = transport
        self._intervalles = dict(INTERVALLES_PAR_DEFAUT if intervalles is None else intervalles)
        self._intervalle_defaut = intervalle_defaut
        self._tentatives = tentatives
        self._delai_initial = delai_initial
        self._dormir = dormir
        self._maintenant = maintenant
        self._dernier_appel: dict[str, float] = {}

    def get(self, ats: str, url: str) -> Reponse:
        """Réponse de l'ATS ; un 429 est repris (délai doublé, `Retry-After` respecté)."""
        delai = self._delai_initial
        for tentative in range(1, self._tentatives + 1):
            self._espacer(ats)
            reponse = self._transport.get(url)
            if reponse.statut != 429:
                return reponse
            if tentative < self._tentatives:
                self._dormir(max(delai, _retry_after(reponse)))
                delai *= 2
        raise LimiteDeDebit(f"{ats} : 429 après {self._tentatives} tentatives sur {url}")

    def _espacer(self, ats: str) -> None:
        intervalle = self._intervalles.get(ats, self._intervalle_defaut)
        dernier = self._dernier_appel.get(ats)
        if dernier is not None:
            attente = dernier + intervalle - self._maintenant()
            if attente > 0:
                self._dormir(attente)
        self._dernier_appel[ats] = self._maintenant()


def _retry_after(reponse: Reponse) -> float:
    for nom, valeur in reponse.entetes.items():
        if nom.lower() == "retry-after":
            try:
                return float(valeur)
            except ValueError:  # date HTTP : on s'en tient au backoff
                return 0.0
    return 0.0


class TransportHttpx:
    """Transport réel : GET avec `httpx`, JSON décodé (`None` si le corps n'est pas du JSON)."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(
            timeout=20.0, headers={"User-Agent": "assistant-emploi"}
        )

    def get(self, url: str) -> Reponse:
        reponse = self._client.get(url)
        try:
            corps = reponse.json()
        except ValueError:
            corps = None
        return Reponse(reponse.status_code, corps, dict(reponse.headers))
