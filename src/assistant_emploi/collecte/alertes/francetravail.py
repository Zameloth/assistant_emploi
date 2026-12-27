"""Le lecteur des alertes France Travail (`nepasrepondre@offre.francetravail.fr`).

Chaque Offre est une carte repérée par son lien `candidat.francetravail.fr/offres/recherche/
detail/<id>` : ce lien porte le titre, puis (après un `<br>`) le lieu « <département> - <ville> »
(« 75 - Paris 13e Arrondissement »), précédé de « <entreprise> - » quand France Travail la connaît
(deux `<span>` au lieu d'un). Viennent ensuite deux lignes (`line-height: 1.35`), repérées par
leur icône : `icon-sm-edit` pour le contrat (« Profession libérale » : freelance), `icon-sm-clock`
pour le salaire (« Non renseigné » : inconnu) ; puis l'extrait de description (un `<p>` tronqué par
« ... », gardé comme texte partiel) et « Offre n°<id> ».

L'URL de l'Offre est reconstruite de l'ID seul (`analyser_url` : clé de Source
`francetravail:<id>`), sans les paramètres de suivi du lien. L'entreprise est celle du partenaire
que France Travail relaie : quand l'email ne la donne pas, elle reste vide (l'Offre n'a alors pas de
clé floue : voir `Lecteur.champs_requis`). L'email ne donne pas de date de publication.
Aucune carte : `AucuneOffre`.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from assistant_emploi.collecte.alertes.lecteur import (
    AucuneOffre,
    CartesLues,
    MessageAlerte,
    OffreVue,
)
from assistant_emploi.collecte.ats.texte import normaliser_contrat
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.collecte.vocabulaire import ChampsCollectes

_URL = "https://candidat.francetravail.fr/offres/recherche/detail/{}"


class _Carte:
    def __init__(self, lien: str) -> None:
        self.lien = lien
        self.titre = ""
        self.segments: list[str] = []
        self.lignes: dict[str, str] = {}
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
        self._icone = ""
        self._icone_de_la_ligne = ""
        self._dans_segment = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributs = dict(attrs)
        style = attributs.get("style") or ""
        if tag == "a":
            lien = attributs.get("href") or ""
            if _est_un_lien_d_offre(lien):
                self.cartes.append(_Carte(lien))
                self._dans_lien, self._apres_br = True, False
        elif tag == "img" and (m := _ICONE.search(attributs.get("src") or "")):
            self._icone = m[1]
        elif tag == "br" and self._dans_lien:
            self._apres_br = True
        elif tag == "span" and self._dans_lien and self._apres_br:
            self.cartes[-1].segments.append("")
            self._dans_segment = True
        elif self.cartes and tag == "span" and "line-height: 1.35" in style:
            self.cartes[-1].lignes[self._icone] = ""
            self._champ = "ligne"
            self._icone_de_la_ligne = self._icone
            self._icone = ""  # l'icône ne vaut que pour la ligne qui la suit
        elif self.cartes and tag == "p" and "margin-top:8px" in style:
            self._champ = "extrait"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._dans_lien = False
        elif tag in ("span", "p"):
            self._champ = None
            self._dans_segment = False

    def handle_data(self, data: str) -> None:
        if self.cartes and self.cartes[-1].numero is None and (m := _NUMERO.search(data)):
            self.cartes[-1].numero = m[1]
        if self._champ == "ligne":
            self.cartes[-1].lignes[self._icone_de_la_ligne] += data
        elif self._champ == "extrait":
            self.cartes[-1].extrait += data
        if not self._dans_lien:
            return
        if self._apres_br:
            if self._dans_segment:
                self.cartes[-1].segments[-1] += data
        else:
            self.cartes[-1].titre += data


_ICONE = re.compile(r"/icon-sm-(\w+)\.png")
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
    """Le contrat et le salaire se reconnaissent à leur icône (`edit`, `clock`). Un contrat hors
    vocabulaire (« autre ») reste inconnu."""
    reference = analyser_url(carte.lien)
    identifiant = (reference.id_source if reference else None) or carte.numero
    contrat = normaliser_contrat(_propre(carte.lignes.get("edit", "")))
    salaire = _propre(carte.lignes.get("clock", ""))
    *avant, lieu = [_propre(segment) for segment in carte.segments] or [""]
    texte = _extrait(carte.extrait)
    return OffreVue(
        titre=_propre(carte.titre),
        entreprise=_entreprise(avant[0]) if avant else "",
        lieu=_lieu(lieu),
        url=_URL.format(identifiant) if identifiant else None,
        collectes=ChampsCollectes(contrat=None if contrat == "autre" else contrat),
        texte=texte,
        texte_partiel=texte is not None,  # un extrait d'environ 300 caractères, coupé par « ... »
        salaire_affiche=None if salaire.lower() in ("", "non renseigné") else salaire,
    )


def _entreprise(segment: str) -> str:
    """« Entreprise - » (le tiret sépare du lieu), sans le suffixe pays « - FRANCE »."""
    nom = segment.removesuffix(" -").strip()
    return re.sub(r"\s+-\s+france$", "", nom, flags=re.IGNORECASE)


_LIEU = re.compile(r"(?P<departement>\d{2,3}|2[AB]) - (?P<ville>.+?)(?: Arrondissement)?")


def _lieu(lieu: str) -> str:
    """« 75 - Paris 13e Arrondissement » devient « Paris 13e - 75 », la forme des autres Sources
    dont `extraire_ville` tire la ville. Le département 99 (l'étranger, « 99 - Belgique ») donne
    « étranger, Belgique » : hors France, et le pays n'est pas une ville."""
    if m := _LIEU.fullmatch(lieu):
        if m["departement"] == "99":  # le département de l'étranger : « ville » est le pays
            return f"étranger, {m['ville']}"
        return f"{m['ville']} - {m['departement']}"
    return lieu


def lire_francetravail(message: MessageAlerte) -> CartesLues:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    if not cartes.cartes:
        raise AucuneOffre("aucune carte d'Offre France Travail dans l'email (gabarit changé ?)")
    return CartesLues([_offre(carte) for carte in cartes.cartes])
