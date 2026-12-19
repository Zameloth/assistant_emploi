"""Le client poli des endpoints de site carrière : les règles de `docs/collecte/politesse.md`.

- Le robots.txt de l'hôte est lu avant le premier appel, puis gardé un jour en cache ; un chemin
  qu'il interdit n'est jamais demandé, même s'il répondrait. Un robots.txt absent (4xx) permet
  tout ; injoignable (5xx, réseau), il interdit tout jusqu'à la prochaine tentative.
- Les requêtes vers un même hôte sont espacées de son `Crawl-delay`, et d'au moins
  `intervalle_min` secondes sans lui.
- Le User-Agent est honnête : il nomme l'outil et son dépôt, jamais un navigateur.
- Un 403, un 429 ou une page de challenge (Cloudflare, Incapsula, captcha) **bloque l'hôte** :
  pas de nouvelle tentative, aucun autre appel à cet hôte tant que Théo ne l'a pas débloqué
  (`python -m assistant_emploi.collecte.sites_carriere debloquer <hôte>`). Le blocage est gardé
  (`Blocages`) et compté par une métrique d'alerte de l'exploitation.

Un client par processus : il est sûr entre fils.
"""

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.client import Reponse
from assistant_emploi.collecte.ats.port import ErreurAts
from assistant_emploi.collecte.models import HoteBloque as LigneHoteBloque
from assistant_emploi.collecte.sites_carriere.robots import ReglesRobots

logger = logging.getLogger(__name__)

AGENT = "assistant-emploi"
"""Le jeton produit de notre User-Agent, celui que cherchent les groupes du robots.txt."""
# Un en-tête HTTP est en ASCII : pas d'accent dans le User-Agent.
USER_AGENT = (
    f"{AGENT}/1.0 (outil personnel de recherche d'emploi, faible frequence; "
    "+https://github.com/Zameloth/assistant_emploi/blob/main/docs/collecte/politesse.md)"
)
INTERVALLE_MIN = 2.0
"""L'espacement minimal entre deux requêtes vers un même hôte, sans `Crawl-delay`."""
DUREE_CACHE_ROBOTS = 24 * 3600.0
"""Un robots.txt lu est gardé un jour (RFC 9309, § 2.4)."""


class ErreurSite(ErreurAts):
    """L'endpoint n'a pas pu répondre (réseau, statut ou contenu inattendu). Une `ErreurAts` :
    l'enrichissement par lien se replie comme pour une panne d'ATS."""


class CheminInterdit(ErreurSite):
    """Le robots.txt de l'hôte interdit ce chemin (ou il est injoignable) : rien n'a été demandé."""


class HoteBloque(ErreurSite):
    """L'hôte a répondu 403, 429 ou par un challenge, maintenant ou avant : il n'est plus appelé."""

    def __init__(self, hote: str, motif: str) -> None:
        super().__init__(f"hôte {hote} bloqué : {motif}")
        self.hote = hote
        self.motif = motif


class Blocages(Protocol):
    """Les hôtes bloqués, gardés d'un polling à l'autre."""

    def motif(self, hote: str) -> str | None:
        """Pourquoi l'hôte est bloqué, ou `None` s'il ne l'est pas."""
        ...

    def bloquer(self, hote: str, motif: str) -> None: ...


class BlocagesEnMemoire:
    """Les blocages d'un seul processus (tests, outils ponctuels)."""

    def __init__(self) -> None:
        self._motifs: dict[str, str] = {}

    def motif(self, hote: str) -> str | None:
        return self._motifs.get(hote)

    def bloquer(self, hote: str, motif: str) -> None:
        self._motifs.setdefault(hote, motif)


class BlocagesEnBase:
    """Les blocages de la table `hote_bloque` : ils survivent au redémarrage du worker."""

    def __init__(
        self,
        engine: Engine | Callable[[], Engine],
        maintenant: Callable[[], datetime] | None = None,
    ) -> None:
        """`engine`, ou la fonction qui le donne à l'usage (l'app web n'en a pas au démarrage)."""
        self._moteur = engine
        self._maintenant = maintenant or (lambda: datetime.now(UTC))

    @property
    def _engine(self) -> Engine:
        return self._moteur if isinstance(self._moteur, Engine) else self._moteur()

    def motif(self, hote: str) -> str | None:
        with Session(self._engine) as session:
            ligne = session.get(LigneHoteBloque, hote)
            return ligne.motif if ligne else None

    def bloquer(self, hote: str, motif: str) -> None:
        with Session(self._engine) as session, session.begin():
            if session.get(LigneHoteBloque, hote) is None:
                session.add(LigneHoteBloque(hote=hote, motif=motif, bloque_le=self._maintenant()))

    def lister(self) -> list[LigneHoteBloque]:
        with Session(self._engine) as session:
            lignes = list(session.scalars(select(LigneHoteBloque).order_by(LigneHoteBloque.hote)))
            session.expunge_all()
            return lignes

    def debloquer(self, hote: str) -> bool:
        """Retire le blocage ; faux si l'hôte n'était pas bloqué."""
        with Session(self._engine) as session, session.begin():
            resultat = session.execute(delete(LigneHoteBloque).where(LigneHoteBloque.hote == hote))
            return bool(resultat.rowcount)  # type: ignore[attr-defined]


class TransportSite(Protocol):
    def envoyer(self, methode: str, url: str, *, corps: Any = None) -> Reponse:
        """Une requête, sans reprise ; `corps` est envoyé en JSON."""
        ...


_MARQUES_DE_CHALLENGE = (
    "cf-chl",
    "challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "_incapsula_resource",
    "incapsula incident",
    "px-captcha",
    "captcha",
    "are you a robot",
    "êtes-vous un robot",
)


def _challenge(reponse: Reponse) -> bool:
    """Une page anti-robot à la place de la ressource. Un corps JSON n'en est jamais une (une
    description d'Offre peut citer un captcha)."""
    if (reponse.entete("cf-mitigated") or "").lower() == "challenge":
        return True
    if reponse.corps is not None:
        return False
    texte = reponse.texte.lower()
    return any(marque in texte for marque in _MARQUES_DE_CHALLENGE)


@dataclass
class _Robots:
    regles: ReglesRobots
    lu_a: float
    durable: bool
    """Faux pour un robots.txt injoignable : il est redemandé au prochain appel."""


class ClientPoli:
    def __init__(
        self,
        transport: TransportSite,
        blocages: Blocages,
        *,
        intervalle_min: float = INTERVALLE_MIN,
        duree_cache_robots: float = DUREE_CACHE_ROBOTS,
        dormir: Callable[[float], None] = time.sleep,
        maintenant: Callable[[], float] = time.monotonic,
    ) -> None:
        self._transport = transport
        self._blocages = blocages
        self._intervalle_min = intervalle_min
        self._duree_cache_robots = duree_cache_robots
        self._dormir = dormir
        self._maintenant = maintenant
        self._robots: dict[str, _Robots] = {}
        self._dernier_appel: dict[str, float] = {}
        self._verrou = threading.Lock()

    def get(self, url: str) -> Reponse:
        return self._envoyer("GET", url, None)

    def post_json(self, url: str, corps: Mapping[str, Any]) -> Reponse:
        return self._envoyer("POST", url, dict(corps))

    def _envoyer(self, methode: str, url: str, corps: Any) -> Reponse:
        parties = urlsplit(url)
        hote = (parties.hostname or "").lower()
        self._verifier_non_bloque(hote)
        regles = self._regles(parties.scheme, hote)
        chemin = parties.path + (f"?{parties.query}" if parties.query else "")
        if not regles.autorise(chemin):
            raise CheminInterdit(f"{hote} : le robots.txt interdit {parties.path}")
        reponse = self._demander(hote, methode, url, corps, regles.crawl_delay)
        self._verifier_reponse(hote, parties.path, reponse)
        return reponse

    def _verifier_non_bloque(self, hote: str) -> None:
        if (motif := self._blocages.motif(hote)) is not None:
            raise HoteBloque(hote, motif)

    def _regles(self, schema: str, hote: str) -> ReglesRobots:
        maintenant = self._maintenant()
        connu = self._robots.get(hote)
        if connu and connu.durable and maintenant - connu.lu_a < self._duree_cache_robots:
            return connu.regles
        url = f"{schema}://{hote}/robots.txt"
        try:
            reponse = self._demander(hote, "GET", url, None, None)
        except ErreurSite:
            reponse = None
        if reponse is not None:
            self._verifier_reponse(hote, "/robots.txt", reponse, robots=True)
        if reponse is not None and 200 <= reponse.statut < 300:
            robots = _Robots(ReglesRobots.lire(reponse.texte, AGENT), maintenant, durable=True)
        elif reponse is not None and 400 <= reponse.statut < 500:
            robots = _Robots(ReglesRobots.tout_permettre(), maintenant, durable=True)
        else:
            logger.warning("robots.txt de %s injoignable : rien n'est demandé à l'hôte", hote)
            robots = _Robots(ReglesRobots.tout_interdire(), maintenant, durable=False)
        self._robots[hote] = robots
        return robots.regles

    def _verifier_reponse(
        self, hote: str, chemin: str, reponse: Reponse, *, robots: bool = False
    ) -> None:
        if reponse.statut in (403, 429):
            motif = f"{reponse.statut} sur {chemin}"
        elif _challenge(reponse) and not (robots and reponse.statut == 200):
            # Un robots.txt servi en HTML (page de maintenance) n'est pas un challenge en soi ;
            # le même texte à la place d'un endpoint l'est.
            motif = f"challenge sur {chemin} (statut {reponse.statut})"
        else:
            return
        self._blocages.bloquer(hote, motif)
        logger.error(
            "Site carrière : hôte %s bloqué (%s) ; plus aucun appel jusqu'au déblocage manuel",
            hote,
            motif,
        )
        raise HoteBloque(hote, motif)

    def _demander(
        self, hote: str, methode: str, url: str, corps: Any, crawl_delay: float | None
    ) -> Reponse:
        self._espacer(hote, max(self._intervalle_min, crawl_delay or 0.0))
        return self._transport.envoyer(methode, url, corps=corps)

    def _espacer(self, hote: str, intervalle: float) -> None:
        """Réserve sous le verrou le prochain créneau de l'hôte, puis l'attend hors du verrou."""
        with self._verrou:
            maintenant = self._maintenant()
            dernier = self._dernier_appel.get(hote)
            creneau = maintenant if dernier is None else max(maintenant, dernier + intervalle)
            self._dernier_appel[hote] = creneau
        if creneau > maintenant:
            self._dormir(creneau - maintenant)


class TransportHttpxSite:
    """Transport réel : une requête `httpx` avec le User-Agent honnête, sans suivre de redirection
    (un `Location` pourrait mener à un chemin que le robots.txt interdit)."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(
            timeout=20.0,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            follow_redirects=False,
        )

    def envoyer(self, methode: str, url: str, *, corps: Any = None) -> Reponse:
        try:
            reponse = self._client.request(methode, url, json=corps)
        except httpx.HTTPError as erreur:  # délai dépassé, connexion refusée, TLS…
            raise ErreurSite(f"erreur réseau sur {urlsplit(url).hostname} : {erreur}") from erreur
        try:
            decode = reponse.json()
        except ValueError:
            decode = None
        return Reponse(reponse.status_code, decode, dict(reponse.headers), reponse.text)
