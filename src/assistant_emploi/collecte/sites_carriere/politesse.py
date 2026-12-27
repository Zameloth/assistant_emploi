"""Le client poli des endpoints de site carrière : les règles de `docs/collecte/politesse.md`.

- Le robots.txt de l'hôte est lu avant le premier appel, puis gardé un jour en cache ; un chemin
  qu'il interdit n'est jamais demandé, même s'il répondrait. Un robots.txt absent (4xx) permet
  tout ; injoignable (5xx, réseau), il interdit tout jusqu'à la prochaine tentative.
- Les requêtes vers un même hôte sont espacées de son `Crawl-delay`, et d'au moins
  `intervalle_min` secondes sans lui.
- Le User-Agent est honnête : il nomme l'outil et son dépôt, jamais un navigateur.
- Un 403, un 429 ou une page de challenge (Cloudflare, Incapsula, captcha) **bloque l'hôte** :
  pas de nouvelle tentative, aucun autre appel à cet hôte tant que l'utilisateur ne l'a pas débloqué
  (`python -m assistant_emploi.collecte.sites_carriere debloquer <hôte>`). Le blocage est gardé
  (`Blocages`) et compté par une métrique d'alerte de l'exploitation.

Un client par processus : il est sûr entre fils. Une requête déjà partie quand un autre fil bloque
l'hôte peut encore aboutir : le blocage arrête les suivantes.
"""

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.client import Reponse
from assistant_emploi.collecte.ats.port import ErreurAts
from assistant_emploi.collecte.models import BlocageHote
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
REDIRECTIONS_ROBOTS = 5
"""Les redirections suivies pour lire un robots.txt ; aucune pour une autre requête."""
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
            ligne = session.get(BlocageHote, hote)
            return ligne.motif if ligne else None

    def bloquer(self, hote: str, motif: str) -> None:
        with Session(self._engine) as session, session.begin():
            if session.get(BlocageHote, hote) is None:
                session.add(BlocageHote(hote=hote, motif=motif, bloque_le=self._maintenant()))

    def lister(self) -> list[BlocageHote]:
        with Session(self._engine) as session:
            lignes = list(session.scalars(select(BlocageHote).order_by(BlocageHote.hote)))
            session.expunge_all()
            return lignes

    def mettre_en_pause(self, hote: str, motif: str) -> bool:
        """Note que l'utilisateur accepte ce blocage : il n'alerte plus, l'hôte reste bloqué. Faux
        si l'hôte n'était pas bloqué."""
        with Session(self._engine) as session, session.begin():
            ligne = session.get(BlocageHote, hote)
            if ligne is None:
                return False
            ligne.en_pause_le, ligne.motif_pause = self._maintenant(), motif
            return True

    def debloquer(self, hote: str) -> bool:
        """Retire le blocage, et la pause avec lui ; faux si l'hôte n'était pas bloqué."""
        with Session(self._engine) as session, session.begin():
            resultat = session.execute(delete(BlocageHote).where(BlocageHote.hote == hote))
            return bool(resultat.rowcount)  # type: ignore[attr-defined]


class TransportSite(Protocol):
    def envoyer(self, methode: str, url: str, *, corps: Any = None) -> Reponse:
        """Une requête, sans reprise ; `corps` est envoyé en JSON."""
        ...


_MARQUES_D_ANTI_ROBOT = (
    "cf-chl",
    "challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "_incapsula_resource",
    "incapsula incident",
    "px-captcha",
)
"""Les marques des pages de challenge des anti-robots courants (Cloudflare, Incapsula, PerimeterX),
quel que soit le statut."""
_MARQUES_DE_CAPTCHA = ("captcha", "are you a robot", "êtes-vous un robot")
"""Des marques plus vagues : un challenge seulement si elles remplacent les données (200), pas
dans une page d'erreur qui charge reCAPTCHA pour un formulaire de contact."""


def _challenge(reponse: Reponse, *, robots: bool = False) -> bool:
    """Une page anti-robot à la place de la ressource. Un corps JSON n'en est jamais une (une
    description d'Offre peut citer un captcha) ; un robots.txt ne l'est que par l'en-tête
    `cf-mitigated` (une page de maintenance servie à sa place n'en est pas une)."""
    if (reponse.entete("cf-mitigated") or "").lower() == "challenge":
        return True
    if reponse.corps is not None or robots:
        return False
    texte = reponse.texte.lower()
    if any(marque in texte for marque in _MARQUES_D_ANTI_ROBOT):
        return True
    return reponse.statut == 200 and any(marque in texte for marque in _MARQUES_DE_CAPTCHA)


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
        self._verrous_robots: dict[str, threading.Lock] = {}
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
        """Les règles du robots.txt de l'hôte, lu une fois par jour : des fils concurrents
        attendent la lecture en cours au lieu de le demander chacun."""
        with self._verrou:
            verrou_hote = self._verrous_robots.setdefault(hote, threading.Lock())
        with verrou_hote:
            maintenant = self._maintenant()
            connu = self._robots.get(hote)
            if connu and connu.durable and maintenant - connu.lu_a < self._duree_cache_robots:
                return connu.regles
            robots = self._lire_robots(f"{schema}://{hote}/robots.txt", hote, maintenant)
            self._robots[hote] = robots
            return robots.regles

    def _lire_robots(self, url: str, hote: str, maintenant: float) -> _Robots:
        """Lit le robots.txt en suivant au plus 5 redirections (RFC 9309, § 2.3.1.2)."""
        reponse: Reponse | None = None
        for _ in range(REDIRECTIONS_ROBOTS + 1):
            cible = (urlsplit(url).hostname or "").lower()
            self._verifier_non_bloque(cible)
            try:
                reponse = self._demander(cible, "GET", url, None, None)
            except ErreurSite:
                reponse = None
                break
            self._verifier_reponse(cible, urlsplit(url).path, reponse, robots=True)
            location = reponse.entete("location")
            if not (300 <= reponse.statut < 400 and location):
                break
            url = urljoin(url, location)
        if reponse is not None and 200 <= reponse.statut < 300:
            return _Robots(ReglesRobots.lire(reponse.texte, AGENT), maintenant, durable=True)
        if reponse is not None and 400 <= reponse.statut < 500:
            return _Robots(ReglesRobots.tout_permettre(), maintenant, durable=True)
        logger.warning("robots.txt de %s injoignable : rien n'est demandé à l'hôte", hote)
        return _Robots(ReglesRobots.tout_interdire(), maintenant, durable=False)

    def _verifier_reponse(
        self, hote: str, chemin: str, reponse: Reponse, *, robots: bool = False
    ) -> None:
        if reponse.statut in (403, 429):
            motif = f"{reponse.statut} sur {chemin}"
        elif _challenge(reponse, robots=robots):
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
