"""Le lecteur des alertes TotalEnergies (`careers-jobposting@mail02.totalenergies.com`).

L'email ne donne que le titre de chaque Offre, comme texte d'un lien, entre la phrase
d'introduction (« … correspond(ent) à l'alerte […] mise en place : ») et « Cliquez ici pour
consulter la liste complète des offres » : ni lieu, ni contrat, ni référence. L'entreprise est
fixée à TotalEnergies.

Tous les liens de l'email ont la même forme, y compris la modification de l'alerte et le
désabonnement : seule leur place les distingue. Un lien hors des deux repères n'est donc jamais
rendu, ni suivi ; si l'un des repères manque, aucun lien ne l'est (`AucuneOffre`). Un lien sans
titre ou sans adresse est ignoré (journal, sans son contenu).

Le lien du titre est rendu comme `lien_de_suivi`, que la lecture résout par le réseau
(`LiensDeSuivi`) en `jobs.totalenergies.com/<langue>/careers/JobDetail/<slug>/<id>`, d'où la clé
de Source `totalenergies:<id>`. La page n'est jamais chargée, et le `uid` de l'URL d'arrivée n'est
jamais gardé (`normaliser_url`).
"""

import logging
import re
from dataclasses import dataclass
from html.parser import HTMLParser

from assistant_emploi.collecte.alertes.lecteur import (
    AucuneOffre,
    CartesLues,
    MessageAlerte,
    OffreVue,
)

logger = logging.getLogger(__name__)

ENTREPRISE = "TotalEnergies"

_INTRODUCTION = re.compile(
    r"correspond\S*\s+à\s+l['’]alerte\s[^:]*?\bmise\s+en\s+place", re.IGNORECASE
)
"""Jusqu'au bout de la phrase : un lien qu'elle porterait n'est pas une Offre."""
_FIN = re.compile(r"cliquez\s+ici\s+pour\s+consulter", re.IGNORECASE)


@dataclass
class _Lien:
    adresse: str | None
    debut: int
    """Sa place dans le texte de l'email, comme `fin`."""
    fin: int


class _TexteEtLiens(HTMLParser):
    """Le texte de l'email, d'un seul tenant (les balises coupent jusqu'aux mots), et la place de
    ses liens."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texte = ""
        self.liens: list[_Lien] = []
        self._dans_lien = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._dans_lien = True
            place = len(self.texte)
            self.liens.append(_Lien(dict(attrs).get("href"), place, place))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._dans_lien = False

    def handle_data(self, data: str) -> None:
        self.texte += data
        if self._dans_lien:
            self.liens[-1].fin = len(self.texte)


def _liens_d_offre(email: _TexteEtLiens) -> list[_Lien]:
    """Les liens entre les deux repères ; aucun si l'un d'eux manque."""
    introduction = _INTRODUCTION.search(email.texte)
    fin = _FIN.search(email.texte, introduction.end()) if introduction else None
    if introduction is None or fin is None:
        return []
    return [
        lien for lien in email.liens if lien.debut >= introduction.end() and lien.fin <= fin.start()
    ]


def lire_totalenergies(message: MessageAlerte) -> CartesLues:
    email = _TexteEtLiens()
    email.feed(message.corps_html or "")
    email.close()
    liens = _liens_d_offre(email)
    offres = [
        OffreVue(titre=titre, entreprise=ENTREPRISE, lien_de_suivi=lien.adresse)
        for lien in liens
        if (titre := " ".join(email.texte[lien.debut : lien.fin].split())) and lien.adresse
    ]
    if ignorees := len(liens) - len(offres):
        # Sans le contenu des liens : seulement leur nombre.
        logger.warning(
            "Alerte TotalEnergies : %d carte(s) ignorée(s) (titre ou lien illisible)", ignorees
        )
    if not offres:
        raise AucuneOffre("aucune Offre TotalEnergies dans l'email (gabarit changé ?)")
    return CartesLues(offres, ignorees)
