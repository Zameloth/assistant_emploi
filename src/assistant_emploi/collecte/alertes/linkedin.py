"""Le lecteur des alertes LinkedIn (`jobalerts-noreply@linkedin.com`).

Chaque Offre est une carte `data-test-id="job-card"` : le lien `linkedin.com/comm/jobs/view/<id>/`
(l'ID de la Source), le titre, puis « Entreprise · Lieu (Mode) », et des mentions (« Recrutement
actif », « Candidature simplifiée », relations et anciens collègues, ces dernières ignorées).
"""

import re
from html.parser import HTMLParser
from typing import Final

from assistant_emploi.collecte.alertes.lecteur import (
    AucuneOffre,
    CartesLues,
    MessageAlerte,
    OffreVue,
)
from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Mention, Teletravail

_LIEN_OFFRE = re.compile(r"^https?://(?:[\w-]+\.)*linkedin\.com/comm/jobs/view/(\d+)")
_MODE_EN_FIN = re.compile(r"^(?P<lieu>.*?)\s*\((?P<mode>[^()]*)\)\s*$")

MODES: Final[dict[str, Teletravail]] = {
    "hybride": "hybride",
    "sur site": "sur_site",
    "à distance": "full_remote",
}
MENTIONS: Final[dict[str, Mention]] = {
    "recrutement actif": "recrutement_actif",
    "candidature simplifiée": "candidature_simplifiee",
}


class _Carte:
    def __init__(self) -> None:
        self.url: str | None = None
        self.titre = ""
        self.sous_titre = ""
        self.mentions: list[str] = []


class _Cartes(HTMLParser):
    """Les cartes d'Offre de l'email, dans l'ordre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cartes: list[_Carte] = []
        self._courante: _Carte | None = None
        self._profondeur_td = 0
        self._td_de_carte = 0
        self._champ: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributs = dict(attrs)
        classes = (attributs.get("class") or "").split()
        if tag == "td":
            self._profondeur_td += 1
            if attributs.get("data-test-id") == "job-card":
                self._courante = _Carte()
                self.cartes.append(self._courante)
                self._td_de_carte = self._profondeur_td
        if self._courante is None:
            return
        if tag == "a":
            m = _LIEN_OFFRE.match(attributs.get("href") or "")
            if m and self._courante.url is None:
                self._courante.url = f"https://www.linkedin.com/comm/jobs/view/{m[1]}/"
            if "font-bold" in classes:
                self._champ = "titre"
        elif tag == "p" and "text-system-gray-100" in classes:
            self._champ = "sous_titre"
        elif tag == "p" and "job-card-flavor__detail" in classes:
            self._champ = "mention"
            self._courante.mentions.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("a", "p"):
            self._champ = None
        if tag == "td":
            if self._courante is not None and self._profondeur_td == self._td_de_carte:
                self._courante = None
            self._profondeur_td -= 1

    def handle_data(self, data: str) -> None:
        if self._courante is None or self._champ is None:
            return
        if self._champ == "titre":
            self._courante.titre += data
        elif self._champ == "sous_titre":
            self._courante.sous_titre += data
        else:
            self._courante.mentions[-1] += data


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def lire_linkedin(message: MessageAlerte) -> CartesLues:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    if not cartes.cartes:
        raise AucuneOffre("aucune Offre LinkedIn reconnue (gabarit changé ?)")
    offres = []
    for carte in cartes.cartes:
        entreprise, _, lieu = _propre(carte.sous_titre).partition(" · ")
        teletravail = None
        if m := _MODE_EN_FIN.match(lieu):
            mode = MODES.get(m["mode"].strip().lower())
            if mode is not None:
                lieu, teletravail = m["lieu"], mode
        mentions = tuple(
            MENTIONS[cle] for texte in carte.mentions if (cle := _propre(texte).lower()) in MENTIONS
        )
        offres.append(
            OffreVue(
                titre=_propre(carte.titre),
                entreprise=entreprise,
                lieu=lieu,
                url=carte.url,
                collectes=ChampsCollectes(teletravail=teletravail),
                mentions=mentions,
            )
        )
    return CartesLues(offres)
