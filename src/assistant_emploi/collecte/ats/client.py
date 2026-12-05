"""Client HTTP des ATS : réponse minimale, régulation des appels et client factice.

Le factice (`ClientEnregistre`) remplace le client HTTP, pas les adaptateurs : ce sont eux qui
portent la connaissance de chaque API (URL, forme des réponses, normalisation), donc c'est eux
qu'il faut exercer contre des réponses enregistrées. Un factice au niveau du port `Ats`
ne testerait rien de cette connaissance.
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Protocol

import httpx

from assistant_emploi.collecte.ats.port import ErreurAts, LimiteDeDebit


@dataclass(frozen=True)
class Reponse:
    statut: int
    corps: Any = None  # JSON décodé, `None` si le corps n'est pas du JSON
    entetes: Mapping[str, str] = field(default_factory=dict)
    texte: str = ""
    """Le corps brut, pour une page HTML (le formulaire public d'une Offre Lever)."""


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
ATTENTE_MAX = 60.0


class ClientRegule:
    """Espace les appels par ATS (chaque ATS a son rythme) autour d'un transport HTTP.

    Un 429 est repris avec un backoff exponentiel, plafonné à `ATTENTE_MAX` secondes.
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
        maintenant_http: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._transport = transport
        self._intervalles = dict(INTERVALLES_PAR_DEFAUT if intervalles is None else intervalles)
        self._intervalle_defaut = intervalle_defaut
        self._tentatives = tentatives
        self._delai_initial = delai_initial
        self._dormir = dormir
        self._maintenant = maintenant
        self._maintenant_http = maintenant_http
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
                attente = max(delai, self._retry_after(reponse))
                self._dormir(min(attente, ATTENTE_MAX))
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

    def _retry_after(self, reponse: Reponse) -> float:
        """Secondes demandées par `Retry-After` (entier ou date HTTP) ; 0 sinon."""
        valeur = next((v for n, v in reponse.entetes.items() if n.lower() == "retry-after"), None)
        if valeur is None:
            return 0.0
        try:
            return max(0.0, float(valeur))
        except ValueError:
            pass
        try:
            date = parsedate_to_datetime(valeur)
        except (TypeError, ValueError):
            return 0.0
        if date.tzinfo is None:
            date = date.replace(tzinfo=UTC)
        return max(0.0, (date - self._maintenant_http()).total_seconds())


class TransportHttpx:
    """Transport réel : GET avec `httpx`, JSON décodé (`None` si le corps n'est pas du JSON)."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(
            timeout=20.0, headers={"User-Agent": "assistant-emploi"}
        )

    def get(self, url: str) -> Reponse:
        try:
            reponse = self._client.get(url)
        except httpx.HTTPError as erreur:  # délai dépassé, connexion refusée, TLS…
            raise ErreurAts(f"erreur réseau sur {url} : {erreur}") from erreur
        try:
            corps = reponse.json()
        except ValueError:
            corps = None
        return Reponse(reponse.status_code, corps, dict(reponse.headers), reponse.text)
