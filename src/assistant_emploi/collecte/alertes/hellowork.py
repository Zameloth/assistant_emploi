"""Le lecteur des alertes HelloWork (`alerte@emails.hellowork.com`) et de ses recommandations sur
le profil (`notification@emails.hellowork.com`), au même gabarit.

Chaque Offre est une carte `bg-dark-cards` : le titre (lien `font-mob-16`), l'entreprise (cellule
`dark-style-color`, suivie parfois d'un badge « Super recruteur », ignoré), puis des étiquettes
`bg-dark-tags` : le lieu avec son département (« Paris 15e - 75 »), le contrat et le salaire quand
il est affiché (`salaire_affiche`). Les sections qui suivent la sélection (« Ces offres publiées
dernièrement… », « Quand on a vu ces offres, on a pensé à vous ») sont des cartes pareilles : elles
sont lues aussi. L'email ne donne aucune date de publication. Aucune carte : `AucuneOffre`.

L'email ne donne que des liens de suivi (`emails.hellowork.com/clic/<uuid>/<n>/<signature>/
<charge>`, un par lien de l'email). Leur dernier segment est du base64url de « adresse du
destinataire🪢URL de l'Offre » : le lecteur en décode l'URL de l'Offre du titre,
`hellowork.com/fr-fr/emplois/<id>.html` (clé de Source `hellowork:<id>`), sans aucune requête, et
ne garde jamais l'adresse. Si le lien ne se décode pas ainsi (format changé), l'Offre vue porte
`lien_de_suivi`, que la lecture résout par le réseau (`LiensDeSuivi`) : le lecteur, fonction pure,
ne le fait jamais.
"""

import base64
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


_URL_CODEE = re.compile(r"https://[^\s\U0001faa2]+")
"""L'URL codée, arrêtée au séparateur 🪢 quel que soit l'ordre de l'adresse et de l'URL."""


def _url_decodee(lien: str) -> str | None:
    """L'URL de l'Offre codée dans le dernier segment du lien de suivi, reconstruite à partir de
    son seul ID (`https://www.hellowork.com/fr-fr/emplois/<id>.html`) : ni paramètre, ni
    identifiant d'utilisateur, ni morceau de l'adresse du destinataire ne peuvent la suivre.
    `None` si le lien ne la porte pas, ou sur toute `ValueError` (crochet mal fermé, netloc
    invalide…) : le lien passe alors par le repli réseau. Le texte décodé ne sort jamais d'ici,
    même dans une exception."""
    try:
        morceaux = urlsplit(lien)
        if morceaux.hostname != "emails.hellowork.com" or not morceaux.path.startswith("/clic/"):
            return None
        charge = morceaux.path.rsplit("/", 1)[-1]
        texte = base64.urlsafe_b64decode(charge + "=" * (-len(charge) % 4)).decode()
        trouvee = _URL_CODEE.search(texte)
        reference = analyser_url(trouvee[0]) if trouvee else None
    except ValueError:  # binascii.Error et UnicodeDecodeError en sont aussi
        return None
    if reference is None or reference.source != "hellowork" or not reference.id_source:
        return None
    return f"https://www.hellowork.com/fr-fr/emplois/{reference.id_source}.html"


def _offre(carte: _Carte) -> OffreVue:
    """Les étiquettes viennent dans l'ordre lieu, contrat, salaire ; seul le salaire est facultatif.
    Un contrat inconnu (« autre ») reste inconnu."""
    lieu, *autres = [_propre(e) for e in carte.etiquettes] or [""]
    salaire = next((e for e in autres if "€" in e), None)
    contrat = next(
        (c for e in autres if "€" not in e and (c := normaliser_contrat(e)) not in (None, "autre")),
        None,
    )
    url = _url_decodee(carte.lien) if carte.lien else None
    return OffreVue(
        titre=_propre(carte.titre),
        entreprise=_propre(carte.entreprise),
        lieu=lieu,
        url=url,
        lien_de_suivi=None if url else carte.lien,
        collectes=ChampsCollectes(contrat=contrat),
        salaire_affiche=salaire,
    )


def lire_hellowork(message: MessageAlerte) -> CartesLues:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    if not cartes.cartes:
        raise AucuneOffre("aucune carte d'Offre HelloWork dans l'email (gabarit changé ?)")
    return CartesLues([_offre(carte) for carte in cartes.cartes])
