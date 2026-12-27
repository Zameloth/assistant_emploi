"""Le lecteur des alertes Thales (`opportunities@careeralerts.thalesgroup.com`).

Chaque Offre est une carte : un lien SendGrid dont le texte est le titre, un `span` de classe
`js-job-location` (« Ville, Département, code postal »), puis un lien « Postuler », ignoré. Le lieu
donne l'Offre ; son titre est le texte du dernier lien qui le précède dans sa carte. Un lien que ne
suit aucun lieu (en-tête, pied d'email, désabonnement) n'est donc jamais rendu, ni suivi.
L'entreprise est fixée à Thales. L'email ne donne ni contrat ni date de publication. Une carte sans
titre ou sans lien est ignorée (journal, sans son contenu) ; aucune carte lisible : `AucuneOffre`.

L'email ne porte aucune référence, à la différence d'Orange : le lien du titre est rendu comme
`lien_de_suivi`, que la lecture résout par le réseau (`LiensDeSuivi`) en
`careers.thalesgroup.com/fr/fr/job/<ref>/<slug>`, d'où la clé de Source `thales:<ref>`. La page
n'est jamais chargée, et le `userId` de l'URL d'arrivée n'est jamais gardé (`normaliser_url`).
"""

import logging
from dataclasses import dataclass
from html.parser import HTMLParser

from assistant_emploi.collecte.alertes.lecteur import (
    AucuneOffre,
    CartesLues,
    MessageAlerte,
    OffreVue,
)

logger = logging.getLogger(__name__)

ENTREPRISE = "Thales"


@dataclass
class _Carte:
    titre: str = ""
    lien: str | None = None
    lieu: str = ""


class _Cartes(HTMLParser):
    """Les cartes d'Offre de l'email, dans l'ordre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cartes: list[_Carte] = []
        self._candidate = _Carte()
        self._dans_lien = False
        self._dans_lieu = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributs = dict(attrs)
        if tag == "a":
            self._dans_lien = True
            self._candidate = _Carte(lien=attributs.get("href"))
        elif tag == "span" and "js-job-location" in (attributs.get("class") or "").split():
            self._dans_lieu = True
            self.cartes.append(self._candidate)
            self._candidate = _Carte()

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._dans_lien = False
            if _propre(self._candidate.titre).lower().startswith("postuler"):
                self._candidate = _Carte()  # il clôt la carte précédente
        elif tag == "span":
            self._dans_lieu = False

    def handle_data(self, data: str) -> None:
        if self._dans_lieu:
            self.cartes[-1].lieu += data
        elif self._dans_lien:
            self._candidate.titre += data


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def _offre(carte: _Carte) -> OffreVue | None:
    titre = _propre(carte.titre)
    if not titre or not carte.lien:
        return None
    return OffreVue(
        titre=titre, entreprise=ENTREPRISE, lieu=_propre(carte.lieu), lien_de_suivi=carte.lien
    )


def lire_thales(message: MessageAlerte) -> CartesLues:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    offres = [offre for carte in cartes.cartes if (offre := _offre(carte)) is not None]
    if ignorees := len(cartes.cartes) - len(offres):
        # Sans le contenu des cartes : seulement leur nombre.
        logger.warning("Alerte Thales : %d carte(s) ignorée(s) (titre ou lien illisible)", ignorees)
    if not offres:
        raise AucuneOffre("aucune carte d'Offre Thales dans l'email (gabarit changé ?)")
    return CartesLues(offres, ignorees)
