"""Le lecteur des alertes Welcome to the Jungle (WTTJ, `alerts@welcometothejungle.com`) : les
Offres des entreprises suivies, une dizaine par email.

Chaque Offre est une table `job-item` ; sa table `job-item-inner` donne l'entreprise (premier
lien), le titre (second lien) puis « Contrat - Ville » (« CDI - Paris »). L'email ne donne ni date
de publication, ni texte, ni salaire. Aucune carte : `AucuneOffre`.

L'URL de l'Offre n'est pas dans l'email : ses liens sont des liens SendGrid
(`t.welcometothejungle.com/ls/click?upn=…`), dont le paramètre est opaque (rien de décodable, à la
différence de HelloWork). Le lien du titre est donc rendu comme `lien_de_suivi`, que la lecture
résout par le réseau (`LiensDeSuivi`) en `welcometothejungle.com/<langue>/companies/<entreprise>/
jobs/<slug>`, d'où la clé de Source `wttj:<entreprise>/<slug>` ; le lecteur, fonction pure, ne le
fait jamais. La page WTTJ n'est jamais chargée (voir `liens.LiensDeSuiviHttp`).
"""

from html.parser import HTMLParser

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.ats.texte import normaliser_contrat
from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Contrat

_SEPARATEUR = " - "


class _Carte:
    def __init__(self) -> None:
        self.liens: list[str | None] = []
        self.textes_des_liens: list[str] = []
        self.autres_textes: list[str] = []


class _Cartes(HTMLParser):
    """Les cartes d'Offre de l'email, dans l'ordre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cartes: list[_Carte] = []
        self._courante: _Carte | None = None
        self._profondeur_table = 0
        self._table_de_carte = 0
        self._dans_lien = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributs = dict(attrs)
        if tag == "table":
            self._profondeur_table += 1
            if "job-item-inner" in (attributs.get("class") or "").split():
                self._courante = _Carte()
                self.cartes.append(self._courante)
                self._table_de_carte = self._profondeur_table
        elif tag == "a" and self._courante is not None:
            self._dans_lien = True
            self._courante.liens.append(attributs.get("href"))
            self._courante.textes_des_liens.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._dans_lien = False
        elif tag == "table":
            if self._courante is not None and self._profondeur_table == self._table_de_carte:
                self._courante = None
            self._profondeur_table -= 1

    def handle_data(self, data: str) -> None:
        if self._courante is None:
            return
        if self._dans_lien:
            self._courante.textes_des_liens[-1] += data
        elif data.strip():
            self._courante.autres_textes.append(data)


def _propre(texte: str) -> str:
    return " ".join(texte.split())


def _contrat_et_lieu(detail: str) -> tuple[Contrat | None, str]:
    """« CDI - Paris » : le contrat puis le lieu. Avec le séparateur, le lieu est toujours ce qui le
    suit, même si le contrat n'est pas reconnu (« Temps partiel - Paris » : contrat inconnu). Sans
    séparateur, un contrat reconnu n'a pas de lieu, et tout autre libellé est un lieu. Un contrat
    inconnu (« autre ») reste inconnu."""
    tete, separateur, queue = detail.partition(_SEPARATEUR)
    contrat = normaliser_contrat(tete)
    contrat = None if contrat == "autre" else contrat
    if separateur:
        return contrat, queue
    return (contrat, "") if contrat else (None, detail)


def _offre(carte: _Carte) -> OffreVue | None:
    if len(carte.liens) < 2:
        return None
    entreprise, titre = _propre(carte.textes_des_liens[0]), _propre(carte.textes_des_liens[1])
    contrat, lieu = _contrat_et_lieu(_propre(" ".join(carte.autres_textes)))
    return OffreVue(
        titre=titre,
        entreprise=entreprise,
        lieu=lieu,
        lien_de_suivi=carte.liens[1],
        collectes=ChampsCollectes(contrat=contrat),
    )


def lire_wttj(message: MessageAlerte) -> list[OffreVue]:
    cartes = _Cartes()
    cartes.feed(message.corps_html or "")
    cartes.close()
    offres = [offre for carte in cartes.cartes if (offre := _offre(carte)) is not None]
    if not offres:
        raise AucuneOffre("aucune carte d'Offre WTTJ dans l'email (gabarit changé ?)")
    return offres
