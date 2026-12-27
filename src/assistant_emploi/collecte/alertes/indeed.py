"""Le lecteur des alertes Indeed (`donotreply@jobalert.indeed.com`).

Chaque Offre est un `<h2>` dont le lien `fr.indeed.com/rc/clk/dl?jk=<jk>` (le `jk` est l'ID de la
Source) porte le titre ; les paragraphes qui suivent donnent l'entreprise, le lieu (« Ville
(dép.) »), puis le salaire, des mentions (« Candidature simplifiée ») et l'ancienneté (« il y a
3 jours », « Publié à l'instant »), qui ferme la carte. Les annonces sponsorisées (liens
`pagead/clk`, sans `jk`) sont écartées. L'ancienneté donne `publiee_le`, approximative : le jour
du message à Paris, moins l'ancienneté.
"""

import logging
import re
from datetime import date, timedelta
from html.parser import HTMLParser
from typing import Final
from urllib.parse import parse_qs, urlparse

from assistant_emploi.collecte.alertes.lecteur import (
    AucuneOffre,
    CartesLues,
    MessageAlerte,
    OffreVue,
)
from assistant_emploi.collecte.vocabulaire import Mention
from assistant_emploi.horloge import PARIS

logger = logging.getLogger(__name__)

MENTIONS: Final[dict[str, Mention]] = {"candidature simplifiée": "candidature_simplifiee"}

_ANCIENNETE = re.compile(
    r"^(?:publié à l'instant|il y a (?:plus de )?(?P<jours>\d+) jours?)$", re.IGNORECASE
)


class _Carte:
    def __init__(self, jk: str) -> None:
        self.jk = jk
        self.titre = ""
        self.paragraphes: list[str] = []


class _Cartes(HTMLParser):
    """Les cartes d'Offre de l'email, dans l'ordre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cartes: list[_Carte] = []
        self.annonces = 0
        """Les liens d'annonce Indeed vus, sponsorisés compris : zéro, c'est un gabarit changé."""
        self.sans_jk = 0
        """Les liens `rc/clk` sans `jk` : si Indeed change son format, plus aucune Offre."""
        self._courante: _Carte | None = None
        self._dans_h2 = False
        self._dans_titre = False
        self._dans_p = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "h2":
            self._dans_h2 = True
            self._courante = None  # un `<h2>` ferme la carte précédente
        elif tag == "a" and self._dans_h2:
            self._lien_d_annonce(dict(attrs).get("href") or "")
        elif tag == "p" and self._courante is not None:
            self._dans_p = True
            self._courante.paragraphes.append("")

    def _lien_d_annonce(self, href: str) -> None:
        url = urlparse(href)
        hote = (url.hostname or "").lower()
        if hote != "indeed.com" and not hote.endswith(".indeed.com"):
            return
        if url.path.startswith("/pagead/clk/"):
            # Sponsorisée : pas de `jk`, donc ni ID de Source ni carte ; ses `<p>` sont ignorés.
            self.annonces += 1
        elif url.path.startswith("/rc/clk/"):
            jk = parse_qs(url.query).get("jk", [""])[0]
            if not jk:
                self.sans_jk += 1
                return
            self.annonces += 1
            self._courante = _Carte(jk)
            self.cartes.append(self._courante)
            self._dans_titre = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "h2":
            self._dans_h2 = False
        elif tag == "a":
            self._dans_titre = False
        elif tag == "p":
            self._dans_p = False
            if self._courante is not None and _ANCIENNETE.match(
                _propre(self._courante.paragraphes[-1])
            ):
                self._courante = None  # l'ancienneté ferme la carte : le pied de l'email suit

    def handle_data(self, data: str) -> None:
        if self._courante is None:
            return
        if self._dans_titre:
            self._courante.titre += data
        elif self._dans_p:
            self._courante.paragraphes[-1] += data


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def _publiee_le(paragraphes: list[str], recu_le: date) -> date | None:
    for p in paragraphes:
        if m := _ANCIENNETE.match(_propre(p)):
            return recu_le - timedelta(days=int(m["jours"] or 0))
    return None


def lire_indeed(message: MessageAlerte) -> CartesLues:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    if cartes.sans_jk:
        logger.warning(
            "Alerte Indeed : %d lien(s) rc/clk sans jk (format changé ?)", cartes.sans_jk
        )
    if not cartes.annonces:
        raise AucuneOffre("aucune Offre ni annonce Indeed reconnue (gabarit changé ?)")
    recu_le = message.recu_le.astimezone(PARIS).date()
    offres = []
    for carte in cartes.cartes:
        if len(carte.paragraphes) < 2:
            raise ValueError(f"carte {carte.jk} sans entreprise ni lieu")
        entreprise, lieu = (_propre(p) for p in carte.paragraphes[:2])
        mentions = tuple(
            MENTIONS[cle] for p in carte.paragraphes if (cle := _propre(p).lower()) in MENTIONS
        )
        offres.append(
            OffreVue(
                titre=_propre(carte.titre),
                entreprise=entreprise,
                lieu=lieu,
                url=f"https://fr.indeed.com/viewjob?jk={carte.jk}",
                mentions=mentions,
                publiee_le=_publiee_le(carte.paragraphes, recu_le),
            )
        )
    return CartesLues(offres, ignorees=cartes.sans_jk)
