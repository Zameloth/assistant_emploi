"""Le lecteur des alertes Orange (`jobs@careeralert.orange.com`).

Chaque Offre est une carte : un lien SendGrid dont le texte est le titre, puis des `span` de classe
`js-job-id` (la référence `IOS-AAAA-NNNN`) et `js-job-location` (`VILLE,PAYS`). La dernière
référence lue donne l'Offre ; le titre est le texte du dernier lien qui la précède (le lien
« Postuler maintenant » qui clôt la carte précédente ne compte pas : un titre vient toujours juste
avant sa référence). L'entreprise est fixée à Orange. L'email ne donne ni contrat ni date de
publication. Une carte sans titre ou sans référence valide est ignorée (journal, sans son
contenu) ; aucune carte lisible : `AucuneOffre`.

L'URL est construite de la référence (`orange.jobs/fr/fr/job/<ref>`, clé de Source `orange:<ref>`) :
le lien de suivi SendGrid n'est jamais résolu, le lecteur ne fait aucune requête.
"""

import logging
from html.parser import HTMLParser

from assistant_emploi.collecte.alertes.lecteur import (
    AucuneOffre,
    CartesLues,
    MessageAlerte,
    OffreVue,
)
from assistant_emploi.collecte.url import analyser_url

logger = logging.getLogger(__name__)

ENTREPRISE = "Orange"


class _Cartes(HTMLParser):
    """Les Offres de l'email, dans l'ordre : référence, titre, lieu."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.offres: list[dict[str, str]] = []
        self._dernier_lien = ""
        self._dans_lien = False
        self._champ: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        if tag == "a":
            self._dans_lien = True
            self._dernier_lien = ""
        elif tag == "span" and "js-job-id" in classes:
            self._champ = "reference"
            self.offres.append({"titre": _propre(self._dernier_lien), "reference": "", "lieu": ""})
        elif tag == "span" and "js-job-location" in classes and self.offres:
            self._champ = "lieu"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._dans_lien = False
        elif tag == "span":
            self._champ = None

    def handle_data(self, data: str) -> None:
        if self._dans_lien:
            self._dernier_lien += data
        elif self._champ is not None:
            self.offres[-1][self._champ] += data


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def _offre(carte: dict[str, str]) -> OffreVue | None:
    """L'Offre d'une carte, ou `None` si son titre manque ou si sa référence n'en est pas une
    (`analyser_url` en juge, comme pour toute URL d'Offre Orange). L'URL est reconstruite de la
    référence validée (en majuscules, sans rien d'autre que ce que l'analyseur a reconnu)."""
    reference = analyser_url(f"https://orange.jobs/fr/fr/job/{_propre(carte['reference'])}")
    if not carte["titre"] or reference is None or reference.source != "orange":
        return None
    return OffreVue(
        titre=carte["titre"],
        entreprise=ENTREPRISE,
        lieu=_propre(carte["lieu"]),
        url=f"https://orange.jobs/fr/fr/job/{reference.id_source}",
    )


def lire_orange(message: MessageAlerte) -> CartesLues:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    offres = [offre for carte in cartes.offres if (offre := _offre(carte))]
    if ignorees := len(cartes.offres) - len(offres):
        # Sans le contenu des cartes : seulement leur nombre.
        logger.warning(
            "Alerte Orange : %s carte%s ignorée%s (référence ou titre illisible)",
            ignorees,
            "s" if ignorees > 1 else "",
            "s" if ignorees > 1 else "",
        )
    if not offres:
        raise AucuneOffre("aucune carte d'Offre Orange dans l'email (gabarit changé ?)")
    return CartesLues(offres, ignorees)
