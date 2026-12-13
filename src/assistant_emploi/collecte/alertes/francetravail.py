"""Le lecteur des alertes France Travail (`nepasrepondre@offre.francetravail.fr`).

Chaque Offre est une carte repérée par son lien `candidat.francetravail.fr/offres/recherche/
detail/<id>` : ce lien porte le titre, puis (après un `<br>`) le lieu « <département> - <ville> »
(« 75 - Paris 13e Arrondissement »), précédé de « <entreprise> - » quand France Travail la connaît
(deux `<span>` au lieu d'un). Viennent ensuite deux lignes (`line-height: 1.35`) : le contrat
et le salaire (« Non renseigné » : inconnu), l'extrait de description (un `<p>` tronqué par « ... »,
gardé comme texte partiel) et « Offre n°<id> ».

L'URL de l'Offre est reconstruite de l'ID seul (`analyser_url` : clé de Source
`francetravail:<id>`), sans les paramètres de suivi du lien. L'entreprise est celle du partenaire
que France Travail relaie : quand l'email ne la donne pas, elle reste vide (l'Offre n'a alors pas de
clé floue : voir `Lecteur.entreprise_facultative`). L'email ne donne pas de date de publication.
Aucune carte : `AucuneOffre`.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.ats.texte import normaliser_contrat
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.collecte.vocabulaire import ChampsCollectes

_URL = "https://candidat.francetravail.fr/offres/recherche/detail/{}"


class _Carte:
    def __init__(self, lien: str) -> None:
        self.lien = lien
        self.titre = ""
        self.segments: list[str] = []
        self.lignes: list[str] = []
        self.extrait = ""
        self.numero: str | None = None


class _Cartes(HTMLParser):
    """Les cartes d'Offre de l'email, dans l'ordre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cartes: list[_Carte] = []
        self._dans_lien = False
        self._apres_br = False
        self._champ: str | None = None
        self._dans_segment = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributs = dict(attrs)
        style = attributs.get("style") or ""
        if tag == "a":
            lien = attributs.get("href") or ""
            if _est_un_lien_d_offre(lien):
                self.cartes.append(_Carte(lien))
                self._dans_lien, self._apres_br = True, False
        elif tag == "br" and self._dans_lien:
            self._apres_br = True
        elif tag == "span" and self._dans_lien and self._apres_br:
            self.cartes[-1].segments.append("")
            self._dans_segment = True
        elif self.cartes and tag == "span" and "line-height: 1.35" in style:
            self.cartes[-1].lignes.append("")
            self._champ = "ligne"
        elif self.cartes and tag == "p" and "margin-top:8px" in style:
            self._champ = "extrait"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._dans_lien = False
        elif tag in ("span", "p"):
            self._champ = None
            self._dans_segment = False

    def handle_data(self, data: str) -> None:
        if self.cartes and (m := _NUMERO.search(data)):
            self.cartes[-1].numero = m[1]
        if self._champ == "ligne":
            self.cartes[-1].lignes[-1] += data
        elif self._champ == "extrait":
            self.cartes[-1].extrait += data
        if not self._dans_lien:
            return
        if self._apres_br:
            if self._dans_segment:
                self.cartes[-1].segments[-1] += data
        else:
            self.cartes[-1].titre += data


_NUMERO = re.compile(r"Offre n°\s*([0-9A-Za-z]+)")


def _est_un_lien_d_offre(lien: str) -> bool:
    morceaux = urlsplit(lien)
    return morceaux.hostname == "candidat.francetravail.fr" and morceaux.path.startswith(
        "/offres/recherche/detail/"
    )


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def _extrait(texte: str) -> str | None:
    lignes = [_propre(ligne) for ligne in texte.splitlines()]
    return "\n".join(ligne for ligne in lignes if ligne) or None


def _offre(carte: _Carte) -> OffreVue:
    """Les deux lignes viennent dans l'ordre contrat, salaire. Un contrat inconnu (« Profession
    libérale ») reste inconnu."""
    reference = analyser_url(carte.lien)
    identifiant = (reference.id_source if reference else None) or carte.numero
    contrat, salaire, *_ = [*(_propre(ligne) for ligne in carte.lignes), "", ""]
    contrat = normaliser_contrat(contrat)
    *avant, lieu = [_propre(segment) for segment in carte.segments] or [""]
    return OffreVue(
        titre=_propre(carte.titre),
        entreprise=avant[0].removesuffix(" -").strip() if avant else "",
        lieu=_lieu(lieu),
        url=_URL.format(identifiant) if identifiant else None,
        collectes=ChampsCollectes(contrat=None if contrat == "autre" else contrat),
        texte=_extrait(carte.extrait),
        salaire_affiche=None if salaire.lower() in ("", "non renseigné") else salaire,
    )


_LIEU = re.compile(r"(?P<departement>\d{2,3}|2[AB]) - (?P<ville>.+?)(?: Arrondissement)?")


def _lieu(lieu: str) -> str:
    """« 75 - Paris 13e Arrondissement » devient « Paris 13e - 75 », la forme des autres Sources
    dont `extraire_ville` tire la ville."""
    if m := _LIEU.fullmatch(lieu):
        return f"{m['ville']} - {m['departement']}"
    return lieu


def lire_francetravail(message: MessageAlerte) -> list[OffreVue]:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    if not cartes.cartes:
        raise AucuneOffre("aucune carte d'Offre France Travail dans l'email (gabarit changé ?)")
    return [_offre(carte) for carte in cartes.cartes]
