"""Le lecteur des alertes Indeed (`donotreply@jobalert.indeed.com`).

Chaque Offre est un `<h2>` dont le lien `fr.indeed.com/rc/clk/dl?jk=<jk>` (le `jk` est l'ID de la
Source) porte le titre ; les paragraphes qui suivent donnent l'entreprise puis le lieu.
"""

import re
from datetime import date, timedelta
from html.parser import HTMLParser
from typing import Final
from urllib.parse import parse_qs, urlparse

from assistant_emploi.collecte.alertes.lecteur import MessageAlerte, OffreVue
from assistant_emploi.collecte.vocabulaire import Mention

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
        self._courante: _Carte | None = None
        self._dans_h2 = False
        self._dans_titre = False
        self._dans_p = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "h2":
            self._dans_h2 = True
            self._courante = None
        elif tag == "a" and self._dans_h2:
            href = dict(attrs).get("href") or ""
            url = urlparse(href)
            jk = parse_qs(url.query).get("jk", [""])[0]
            if url.path.startswith("/rc/clk/") and jk:
                self._courante = _Carte(jk)
                self.cartes.append(self._courante)
                self._dans_titre = True
        elif tag == "p" and self._courante is not None:
            self._dans_p = True
            self._courante.paragraphes.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "h2":
            self._dans_h2 = False
        elif tag == "a":
            self._dans_titre = False
        elif tag == "p":
            self._dans_p = False

    def handle_data(self, data: str) -> None:
        if self._courante is None:
            return
        if self._dans_titre:
            self._courante.titre += data
        elif self._dans_p:
            self._courante.paragraphes[-1] += data


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def _publiee_vers(paragraphes: list[str], recu_le: date) -> date | None:
    for p in paragraphes:
        if m := _ANCIENNETE.match(_propre(p)):
            return recu_le - timedelta(days=int(m["jours"] or 0))
    return None


def lire_indeed(message: MessageAlerte) -> list[OffreVue]:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    offres = []
    for carte in cartes.cartes:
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
                publiee_vers=_publiee_vers(carte.paragraphes, message.recu_le.date()),
            )
        )
    return offres
