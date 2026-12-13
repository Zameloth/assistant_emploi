"""La résolution des liens de suivi des emails d'alerte (HelloWork, WTTJ) vers l'URL de l'Offre.

La lecture des alertes l'appelle entre le lecteur et l'enregistrement des Offres, hors de toute
transaction (`lecture._lire_un_message`) ; un lecteur ne la fait jamais.

Port `LiensDeSuivi` : `resoudre(lien)` rend l'URL de l'Offre, `None` pour un lien qui ne mène à
aucune Offre reconnue, ou lève `LienIndisponible` sur une panne passagère. Adaptateurs :
`LiensDeSuiviHttp` (réel : redirections suivies saut par saut, arrêt dès que le `Location`
désigne un hôte reconnu par `analyser_url`, sans jamais charger cette page, ou au bout de
`SAUTS_MAX` sauts ; requêtes espacées, User-Agent générique, adresses non publiques refusées),
`LiensDeSuiviEnCache` (cache persistant en base autour d'un autre adaptateur : un lien n'est
résolu qu'une fois, même d'une lecture à l'autre) et `LiensDeSuiviFactices` (table, sans réseau).
Décision de Théo : la résolution est acceptée, même si elle compte comme un clic.
"""

import hashlib
import socket
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import LienDeSuiviResolu
from assistant_emploi.collecte.page import est_publique
from assistant_emploi.collecte.url import analyser_url, normaliser_url
from assistant_emploi.horloge import Horloge

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
"""Générique : ni le nom du projet ni une adresse email."""
SAUTS_MAX = 5
"""Les requêtes au plus pour un lien : au-delà, il ne mène à aucune Offre reconnue."""
ESPACEMENT_PAR_DEFAUT = 2.0
"""Les secondes au moins entre deux requêtes, tous liens confondus."""
DELAI_PAR_DEFAUT = 10.0
"""Le délai d'attente d'une réponse, en secondes."""


class LienIndisponible(Exception):
    """Le lien n'a pas pu être suivi cette fois (réseau, délai, 429, 5xx) : rien n'en est retenu,
    une autre lecture pourra le résoudre."""


class LiensDeSuivi(Protocol):
    """Port : l'URL de l'Offre où mène un lien de suivi."""

    def resoudre(self, lien: str) -> str | None:
        """L'URL de l'Offre, sans paramètre de suivi, dès qu'une redirection désigne un hôte
        reconnu par `analyser_url` (cette URL n'est jamais demandée) ; `None` si le lien ne mène
        à aucune Offre reconnue : expiré (4xx), page qui n'en est pas une, plus de `SAUTS_MAX`
        sauts. Lève `LienIndisponible` sur une panne passagère."""
        ...


class LiensDeSuiviFactices:
    """Adaptateur factice : la résolution de chaque lien lue dans une table, jamais de réseau. Une
    valeur `LienIndisponible` est levée ; un lien absent de la table est une erreur du test."""

    def __init__(self, table: Mapping[str, str | LienIndisponible | None]) -> None:
        self._table = dict(table)
        self.appels: list[str] = []

    def resoudre(self, lien: str) -> str | None:
        self.appels.append(lien)
        try:
            resolution = self._table[lien]
        except KeyError:
            raise LookupError(f"aucune résolution enregistrée pour {lien}") from None
        if isinstance(resolution, LienIndisponible):
            raise resolution
        return resolution


class LiensDeSuiviEnCache:
    """Le cache persistant autour d'un adaptateur : une résolution (URL ou lien expiré) est
    gardée en base dès qu'elle est connue, dans sa propre transaction courte, pour ne plus
    jamais redemander le lien, même à une autre lecture ou après un plantage. Une panne
    passagère (`LienIndisponible`) n'est pas gardée."""

    def __init__(self, liens: LiensDeSuivi, engine: Engine, horloge: Horloge) -> None:
        self._liens = liens
        self._engine = engine
        self._horloge = horloge

    def resoudre(self, lien: str) -> str | None:
        empreinte = hashlib.sha256(lien.encode()).hexdigest()
        with Session(self._engine) as session:
            connu = session.get(LienDeSuiviResolu, empreinte)
            if connu is not None:
                return connu.url
        url = self._liens.resoudre(lien)
        with Session(self._engine) as session, session.begin():
            session.merge(
                LienDeSuiviResolu(
                    empreinte=empreinte,
                    url=url,
                    resolu_le=self._horloge.maintenant().astimezone(UTC),
                )
            )
        return url


def resoudre_hote(hote: str) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(hote, None, type=socket.SOCK_STREAM)]


class LiensDeSuiviHttp:
    """Adaptateur réel : les redirections suivies une à une (`follow_redirects=False`)."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        delai: float = ESPACEMENT_PAR_DEFAUT,
        resoudre: Callable[[str], list[str]] = resoudre_hote,
        dormir: Callable[[float], None] = time.sleep,
        maintenant: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client or httpx.Client(timeout=DELAI_PAR_DEFAUT)
        self._client.headers["User-Agent"] = USER_AGENT
        self._delai = delai
        self._resoudre = resoudre
        self._dormir = dormir
        self._maintenant = maintenant
        self._derniere: float | None = None

    def resoudre(self, lien: str) -> str | None:
        url = lien
        for _ in range(SAUTS_MAX):
            if analyser_url(url) is not None:
                return normaliser_url(url)
            if not self._joignable(url):
                return None
            self._espacer()
            try:
                with self._client.stream("GET", url, follow_redirects=False) as reponse:
                    statut = reponse.status_code
                    suite = reponse.headers.get("location") if reponse.is_redirect else None
            except httpx.HTTPError as erreur:  # délai dépassé, connexion refusée, TLS…
                raise LienIndisponible(
                    f"{_hote(url)} injoignable ({type(erreur).__name__})"
                ) from erreur
            finally:
                self._derniere = self._maintenant()
            if statut == 429 or statut >= 500:
                raise LienIndisponible(f"{_hote(url)} a répondu {statut}")
            if not suite:
                return None  # expiré (4xx) ou arrivé sur une page qui n'est pas une Offre
            url = urljoin(url, suite)
        return normaliser_url(url) if analyser_url(url) is not None else None

    def _joignable(self, url: str) -> bool:
        """Une URL http(s) dont l'hôte pointe vers des adresses publiques : la lecture tourne dans
        le worker, qui joint la base et le Dépôt, et une redirection ne doit pas les atteindre.
        Garde simple : elle ne couvre pas un DNS qui répond autre chose à la connexion."""
        morceaux = urlsplit(url)
        if morceaux.scheme.lower() not in {"http", "https"} or not morceaux.hostname:
            return False
        try:
            adresses = self._resoudre(morceaux.hostname)
        except OSError as erreur:
            raise LienIndisponible(f"{morceaux.hostname} introuvable") from erreur
        return bool(adresses) and all(est_publique(a) for a in adresses)

    def _espacer(self) -> None:
        if self._derniere is not None:
            attente = self._delai - (self._maintenant() - self._derniere)
            if attente > 0:
                self._dormir(attente)


@contextmanager
def liens_de_suivi_en_cache(engine: Engine, horloge: Horloge) -> Iterator[LiensDeSuivi]:
    """L'adaptateur réel derrière le cache persistant, le temps d'une lecture des alertes."""
    with httpx.Client(timeout=DELAI_PAR_DEFAUT) as client:
        yield LiensDeSuiviEnCache(LiensDeSuiviHttp(client), engine, horloge)


def _hote(url: str) -> str:
    """L'hôte seul : un lien de suivi porte des identifiants qui n'ont rien à faire au journal."""
    return urlsplit(url).hostname or "?"
