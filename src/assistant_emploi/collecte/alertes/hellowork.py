"""Le lecteur des alertes HelloWork (`alerte@emails.hellowork.com`) et de ses recommandations sur
le profil (`notification@emails.hellowork.com`), au même gabarit.

Chaque Offre est une carte `bg-dark-cards` : le titre (lien `font-mob-16`), l'entreprise (cellule
`dark-style-color`, suivie parfois d'un badge « Super recruteur », ignoré), puis des étiquettes
`bg-dark-tags` : le lieu avec son département (« Paris 15e - 75 »), le contrat et le salaire quand
il est affiché. Les Offres « publiées dernièrement » sous la sélection sont des cartes pareilles :
elles sont lues aussi.

L'email ne donne que des liens de suivi (`emails.hellowork.com/clic/…`, un par lien de l'email) :
celui du titre devient `lien_de_suivi`, que la lecture résout vers `hellowork.com/fr-fr/emplois/
<id>.html` (clé de Source `hellowork:<id>`). Le lecteur, fonction pure, ne le résout jamais.
"""

from html.parser import HTMLParser

from assistant_emploi.collecte.alertes.lecteur import MessageAlerte, OffreVue
from assistant_emploi.collecte.ats.texte import normaliser_contrat
from assistant_emploi.collecte.vocabulaire import ChampsCollectes


class _Carte:
    def __init__(self) -> None:
        self.lien: str | None = None
        self.titre = ""
        self.entreprise = ""
        self.etiquettes: list[str] = []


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
            if "bg-dark-cards" in classes:
                self._courante = _Carte()
                self.cartes.append(self._courante)
                self._td_de_carte = self._profondeur_td
        if self._courante is None:
            return
        if tag == "a" and "font-mob-16" in classes:
            self._champ = "titre"
            self._courante.lien = self._courante.lien or attributs.get("href")
        elif tag == "a" and "bg-dark-tags" in classes:
            self._champ = "etiquette"
            self._courante.etiquettes.append("")
        elif tag == "td" and "dark-style-color" in classes and not self._courante.entreprise:
            self._champ = "entreprise"

    def handle_endtag(self, tag: str) -> None:
        if tag in ("a", "td"):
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
        elif self._champ == "entreprise":
            self._courante.entreprise += data
        else:
            self._courante.etiquettes[-1] += data


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def _offre(carte: _Carte) -> OffreVue:
    """Les étiquettes viennent dans l'ordre lieu, contrat, salaire ; seul le salaire est facultatif.
    Un contrat inconnu (« autre ») reste inconnu."""
    lieu, *autres = [_propre(e) for e in carte.etiquettes] or [""]
    salaire = next((e for e in autres if "€" in e), None)
    contrat = next(
        (c for e in autres if "€" not in e and (c := normaliser_contrat(e)) not in (None, "autre")),
        None,
    )
    return OffreVue(
        titre=_propre(carte.titre),
        entreprise=_propre(carte.entreprise),
        lieu=lieu,
        lien_de_suivi=carte.lien,
        collectes=ChampsCollectes(contrat=contrat),
        salaire=salaire,
    )


def lire_hellowork(message: MessageAlerte) -> list[OffreVue]:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    return [_offre(carte) for carte in cartes.cartes]
