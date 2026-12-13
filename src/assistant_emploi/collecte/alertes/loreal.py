"""Le lecteur des alertes L'Oréal (`no-reply@tbjobalerts.com`).

Chaque Offre est un lien `careers.loreal.com/fr/emploi/<ville>/<slug>/3456/<id>` (suivi de
paramètres `utm_*`) dont le texte est le titre ; les autres liens (recherche, réseaux sociaux) ne
sont pas des Offres. L'email ne donne que le titre : l'entreprise est fixée à L'Oréal, la ville
vient du segment `<ville>` de l'URL (clé de Source `loreal:<id>`), et il n'y a ni contrat ni date
de publication. Aucune Offre : `AucuneOffre`.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue

ENTREPRISE = "L'Oréal"

_OFFRE = re.compile(r"^/fr/emploi/(?P<ville>[^/]+)/[^/]+/3456/\d+/?$")


class _Liens(HTMLParser):
    """Les liens d'Offre de l'email, dans l'ordre, une fois par URL : (URL sans paramètre, ville,
    titre)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.offres: list[tuple[str, str, str]] = []
        self._courant: list[str] | None = None
        self._titre = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        self._courant = None
        morceaux = urlsplit(dict(attrs).get("href") or "")
        if morceaux.hostname == "careers.loreal.com" and (m := _OFFRE.match(morceaux.path)):
            self._courant = [f"https://careers.loreal.com{morceaux.path.rstrip('/')}", m["ville"]]
            self._titre = ""

    def handle_data(self, data: str) -> None:
        if self._courant is not None:
            self._titre += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._courant is not None:
            titre = " ".join(self._titre.split())
            if titre and all(url != self._courant[0] for url, _, _ in self.offres):
                self.offres.append((self._courant[0], self._courant[1], titre))
            self._courant = None


def _ville(segment: str) -> str:
    """« bourg-exemple » → « Bourg-Exemple » : le segment de l'URL, sans accent, rendu lisible."""
    return "-".join(mot.capitalize() for mot in segment.split("-"))


def lire_loreal(message: MessageAlerte) -> list[OffreVue]:
    liens = _Liens()
    liens.feed(message.corps_html or "")
    liens.close()
    if not liens.offres:
        raise AucuneOffre("aucune Offre L'Oréal dans l'email (gabarit changé ?)")
    return [
        OffreVue(titre=titre, entreprise=ENTREPRISE, lieu=_ville(ville), url=url)
        for url, ville, titre in liens.offres
    ]
