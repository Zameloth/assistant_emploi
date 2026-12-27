"""Le lecteur des alertes L'Oréal (`no-reply@tbjobalerts.com`).

Chaque Offre est un lien d'Offre L'Oréal, tel que `analyser_url` le reconnaît
(`careers.loreal.com/fr/emploi/<ville>/<slug>/<tenant>/<id>`, voir `url.LOREAL_TENANT`, suivi de
paramètres `utm_*`) ; son texte est le titre, sauf un texte générique (« Voir l'offre »). Les autres
liens (recherche, réseaux sociaux) ne sont pas des Offres. L'email ne donne que le titre :
l'entreprise est fixée à L'Oréal, la ville vient du segment `<ville>` de l'URL (clé de Source
`loreal:<id>`), et il n'y a ni contrat ni date de publication. Aucune Offre : `AucuneOffre`.
"""

import logging
from html.parser import HTMLParser
from urllib.parse import urlsplit

from assistant_emploi.collecte.alertes.lecteur import (
    AucuneOffre,
    CartesLues,
    MessageAlerte,
    OffreVue,
)
from assistant_emploi.collecte.url import analyser_url

logger = logging.getLogger(__name__)

ENTREPRISE = "L'Oréal"

_LIENS_GENERIQUES = {
    "voir l'offre",
    "voir l'annonce",
    "voir l'offre d'emploi",
    "consulter l'offre",
    "postuler",
    "postuler maintenant",
    "en savoir plus",
    "apply",
    "apply now",
    "view job",
}
"""Les textes de lien qui ne sont pas un titre : un lien « Voir l'offre » placé avant le lien du
titre, vers la même URL, ne le remplace pas."""


def _generique(titre: str) -> bool:
    """Le texte est un libellé générique, quelles que soient la casse, l'apostrophe (« ’ » ou
    « ' ») et la ponctuation ou la flèche qui le suit (« Voir l'offre → »)."""
    simple = titre.lower().replace("’", "'").replace("‘", "'").replace("ʼ", "'")
    return simple.strip(" →›»>…:.!").strip() in _LIENS_GENERIQUES


class _Liens(HTMLParser):
    """Les liens d'Offre de l'email, dans l'ordre, une fois par URL : (URL sans paramètre, ville,
    titre)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.offres: list[tuple[str, str, str]] = []
        self.urls: set[str] = set()
        """Toutes les URL d'Offre vues, avec ou sans titre."""
        self._courant: tuple[str, str] | None = None
        self._texte = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        self._courant = None
        adresse = urlsplit(dict(attrs).get("href") or "")
        url = f"https://{adresse.hostname}{adresse.path.rstrip('/')}" if adresse.hostname else ""
        reference = analyser_url(url) if url else None
        if reference is not None and reference.source == "loreal":
            # `/fr/emploi/<ville>/<slug>/<tenant>/<id>` : la ville suit « emploi ».
            self._courant = (url, adresse.path.split("/")[3])
            self._texte = ""

    def handle_data(self, data: str) -> None:
        if self._courant is not None:
            self._texte += data

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or self._courant is None:
            return
        url, ville = self._courant
        self.urls.add(url)
        titre = " ".join(self._texte.split())
        if titre and not _generique(titre) and all(url != deja for deja, _, _ in self.offres):
            self.offres.append((url, ville, titre))
        self._courant = None


def _ville(segment: str) -> str:
    """« bourg-exemple » → « Bourg-Exemple » : le segment de l'URL, sans accent, rendu lisible."""
    return "-".join(mot.capitalize() for mot in segment.split("-"))


def lire_loreal(message: MessageAlerte) -> CartesLues:
    liens = _Liens()
    liens.feed(message.corps_html or "")
    liens.close()
    if perdues := len(liens.urls) - len(liens.offres):
        # Sans le contenu des liens : seulement leur nombre.
        logger.warning(
            "Alerte L'Oréal : %s Offre%s sans titre ignorée%s (lien générique seulement)",
            perdues,
            "s" if perdues > 1 else "",
            "s" if perdues > 1 else "",
        )
    if not liens.offres:
        raise AucuneOffre("aucune Offre L'Oréal dans l'email (gabarit changé ?)")
    offres = [
        OffreVue(titre=titre, entreprise=ENTREPRISE, lieu=_ville(ville), url=url)
        for url, ville, titre in liens.offres
    ]
    return CartesLues(offres, perdues)
