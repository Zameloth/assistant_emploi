"""La résolution des liens de suivi des emails d'alerte (HelloWork, WTTJ, Thales, TotalEnergies)
vers l'URL de l'Offre.

La lecture des alertes l'appelle entre le lecteur et l'enregistrement des Offres, hors de toute
transaction (`lecture._lire_un_message`), pour une Offre vue qui n'a qu'un `lien_de_suivi` ; un
lecteur ne la fait jamais. Pour WTTJ, Thales et TotalEnergies, rien ne se décode du lien : le réseau
est la seule voie (le `Location` seul : la page de l'Offre n'est jamais demandée). Pour HelloWork,
c'est un repli : son lecteur décode l'URL de l'Offre du lien lui-même, et ne laisse au réseau que
les liens au format inconnu.

Un lien de suivi porte des identifiants, et souvent l'adresse du destinataire : il n'est jamais
écrit dans un journal, une erreur ou la base (seuls son hôte et son empreinte le sont).

Port `LiensDeSuivi` : `resoudre(lien)` rend l'URL de l'Offre, `None` pour un lien qui ne mène à
aucune Offre reconnue, ou lève `LienIndisponible` sur une panne passagère. Adaptateurs :
`LiensDeSuiviHttp` (réel : redirections suivies saut par saut, arrêt dès que le `Location`
est une Offre reconnue par `analyser_url` ou une autre page d'un hôte d'Offres
(`est_hote_d_offres`), sans jamais charger cette page, ou au bout de `SAUTS_MAX`
sauts ; requêtes espacées, User-Agent générique, adresses non publiques refusées),
`LiensDeSuiviEnCache` (cache persistant en base autour d'un autre adaptateur : un lien n'est
résolu qu'une fois, même d'une lecture à l'autre) et `LiensDeSuiviFactice` (table, sans réseau).
Décision de l'utilisateur : la résolution est acceptée, même si elle compte comme un clic.
"""

import hashlib
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC
from typing import Protocol
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import LienDeSuiviResolu
from assistant_emploi.collecte.page import (
    DELAI_PAR_DEFAUT,
    USER_AGENT,
    est_publique,
    resoudre_hote_bloquant,
)
from assistant_emploi.collecte.url import (
    analyser_url,
    est_hote_d_offres,
    est_relais_de_suivi,
    normaliser_url,
)
from assistant_emploi.horloge import Horloge

SAUTS_MAX = 5
"""Les requêtes au plus pour un lien : au-delà, il ne mène à aucune Offre reconnue."""
ESPACEMENT_PAR_DEFAUT = 2.0
"""Les secondes au moins entre deux requêtes, tous liens confondus."""


_STATUTS_PASSAGERS = {403, 429}
"""Un refus (anti-robot, limite de débit) plutôt qu'un lien mort : HelloWork répond 400 ou 404 à
un lien invalide."""


class LienIndisponible(Exception):
    """Le lien n'a pas pu être suivi cette fois (réseau, délai, 403, 429, 5xx, relais qui ne
    redirige pas, adresse non publique, erreur imprévue) : la résolution n'est pas gardée en
    cache, et la lecture enregistre l'Offre sans URL (la clé floue la déduplique). Le message ne
    cite que l'hôte."""


class LiensDeSuivi(Protocol):
    """Port : l'URL de l'Offre où mène un lien de suivi."""

    def resoudre(self, lien: str) -> str | None:
        """L'URL de l'Offre (reconnue par `analyser_url`, sans paramètre de suivi) où mène le
        lien ; `None` s'il ne mène à aucune Offre reconnue. Lève `LienIndisponible` sur une panne
        passagère."""
        ...


class LiensDeSuiviFactice:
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
    passagère (`LienIndisponible`) n'est pas gardée.

    Un `None` est gardé pour toujours : si `analyser_url` apprend à reconnaître un nouvel hôte ou
    un nouveau chemin (#92, WTTJ), les liens qui y menaient restent « expirés » tant que la table
    `lien_de_suivi_resolu` n'est pas vidée (au moins de ses lignes sans URL)."""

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


class LiensDeSuiviHttp:
    """Adaptateur réel : les redirections suivies une à une (`follow_redirects=False`), sans lire
    les corps. Arrêt dès que l'URL est une Offre reconnue (rendue sans être demandée), ou une page
    d'un hôte d'Offres qui n'en est pas une (l'accueil : `None`, sans la demander), ou au bout de
    `SAUTS_MAX` requêtes (`None`). Un 4xx autre que 403 ou une page sans redirection donnent
    `None` ; 403, 429, 5xx, réseau, page servie par un relais (`est_relais_de_suivi`), adresse
    non publique et erreur imprévue lèvent `LienIndisponible`. Les requêtes sont
    espacées d'au moins `espacement` secondes, avec un User-Agent générique."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        espacement: float = ESPACEMENT_PAR_DEFAUT,
        resoudre: Callable[[str], list[str]] = resoudre_hote_bloquant,
        dormir: Callable[[float], None] = time.sleep,
        maintenant: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client or httpx.Client(timeout=DELAI_PAR_DEFAUT)
        self._client.headers["User-Agent"] = USER_AGENT
        self._espacement = espacement
        self._resoudre = resoudre
        self._dormir = dormir
        self._maintenant = maintenant
        self._derniere: float | None = None

    def resoudre(self, lien: str) -> str | None:
        url = _en_https(lien)
        for _ in range(SAUTS_MAX):
            if analyser_url(url) is not None:
                return normaliser_url(url)
            if est_hote_d_offres(url):
                return None  # une page de la Source qui n'est pas une Offre : jamais demandée
            try:
                suite = self._sauter(url)
            except LienIndisponible:
                raise
            except Exception as erreur:  # le message d'une erreur imprévue peut citer le lien
                raise LienIndisponible(f"{hote_du_lien(url)} : {type(erreur).__name__}") from None
            if suite is None:
                return None
            url = suite
        return normaliser_url(url) if analyser_url(url) is not None else None

    def _sauter(self, url: str) -> str | None:
        """L'URL où redirige `url`, sans la suivre ; `None` si elle ne redirige pas (expirée,
        4xx, page qui n'est pas une Offre) ou n'est pas une URL http(s)."""
        if not self._joignable(url):
            return None
        self._espacer()
        try:
            with self._client.stream("GET", url, follow_redirects=False) as reponse:
                statut = reponse.status_code
                suite = reponse.headers.get("location") if reponse.is_redirect else None
        except httpx.HTTPError as erreur:  # délai dépassé, connexion refusée, TLS…
            raise LienIndisponible(
                f"{hote_du_lien(url)} injoignable ({type(erreur).__name__})"
            ) from None
        finally:
            self._derniere = self._maintenant()
        if statut in _STATUTS_PASSAGERS or statut >= 500:
            raise LienIndisponible(f"{hote_du_lien(url)} a répondu {statut}")
        if statut < 400 and not suite and est_relais_de_suivi(url):
            # Un relais ne sert qu'à rediriger : une page dit qu'il refuse le navigateur annoncé
            # (`USER_AGENT` trop ancien), pas que le lien a expiré.
            raise LienIndisponible(f"{hote_du_lien(url)} a répondu {statut} sans rediriger")
        return urljoin(url, suite) if suite else None

    def _joignable(self, url: str) -> bool:
        """Une URL http(s) dont l'hôte pointe vers des adresses publiques : la lecture tourne dans
        le worker, qui joint la base et le Dépôt, et une redirection ne doit pas les atteindre.
        Garde simple : elle ne couvre pas un DNS qui répond autre chose à la connexion."""
        morceaux = urlsplit(url)
        if morceaux.scheme.lower() not in {"http", "https"} or not morceaux.hostname:
            return False
        try:
            adresses = self._resoudre(morceaux.hostname)
        except OSError:
            raise LienIndisponible(f"{morceaux.hostname} introuvable") from None
        if not adresses or not all(est_publique(a) for a in adresses):
            # Peut-être un DNS passager : refusé cette fois, sans tenir le lien pour expiré.
            raise LienIndisponible(f"{morceaux.hostname} pointe vers une adresse non publique")
        return True

    def _espacer(self) -> None:
        if self._derniere is not None:
            attente = self._espacement - (self._maintenant() - self._derniere)
            if attente > 0:
                self._dormir(attente)


@contextmanager
def liens_de_suivi_en_cache(engine: Engine, horloge: Horloge) -> Iterator[LiensDeSuivi]:
    """L'adaptateur réel derrière le cache persistant, le temps d'une lecture des alertes."""
    with httpx.Client(timeout=DELAI_PAR_DEFAUT) as client:
        yield LiensDeSuiviEnCache(LiensDeSuiviHttp(client), engine, horloge)


_HOTES_DE_SUIVI_EN_HTTPS = {"t.welcometothejungle.com"}
"""Les hôtes de suivi dont le lien d'email est en http alors que le serveur redirige tout vers
https : la requête http serait un saut de plus par Offre."""


def _en_https(lien: str) -> str:
    try:
        morceaux = urlsplit(lien)
    except ValueError:
        return lien
    if morceaux.scheme == "http" and morceaux.hostname in _HOTES_DE_SUIVI_EN_HTTPS:
        hote = morceaux.hostname if morceaux.port in (None, 80) else morceaux.netloc
        return urlunsplit(morceaux._replace(scheme="https", netloc=hote))
    return lien


def hote_du_lien(url: str) -> str:
    """L'hôte seul : un lien de suivi porte des identifiants (et l'adresse du destinataire) qui
    n'ont rien à faire dans un journal ni dans une erreur."""
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:
        return "?"
