"""Le lecteur des alertes Orange (`jobs@careeralert.orange.com`).

Chaque Offre est une carte : un lien SendGrid dont le texte est le titre, puis des `span` de classe
`js-job-id` (la référence `IOS-AAAA-NNNN`) et `js-job-location` (`VILLE,PAYS`). La dernière
référence lue donne l'Offre ; le titre est le texte du dernier lien qui la précède (le lien
« Postuler maintenant » qui clôt la carte précédente ne compte pas : un titre vient toujours juste
avant sa référence). L'entreprise est fixée à Orange. L'email ne donne ni contrat ni date de
publication. Aucune carte : `AucuneOffre`.

L'URL est construite de la référence (`orange.jobs/fr/fr/job/<ref>`, clé de Source `orange:<ref>`) :
le lien de suivi SendGrid n'est jamais résolu, le lecteur ne fait aucune requête.
"""

from html.parser import HTMLParser

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue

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


def lire_orange(message: MessageAlerte) -> list[OffreVue]:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    if not cartes.offres:
        raise AucuneOffre("aucune carte d'Offre Orange dans l'email (gabarit changé ?)")
    return [
        OffreVue(
            titre=carte["titre"],
            entreprise=ENTREPRISE,
            lieu=_propre(carte["lieu"]),
            url=f"https://orange.jobs/fr/fr/job/{_propre(carte['reference'])}",
        )
        for carte in cartes.offres
    ]
