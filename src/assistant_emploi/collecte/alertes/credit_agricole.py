"""Le lecteur des alertes Crédit Agricole (`groupecreditagricole@profils.org`, Talentsoft).

L'email est une suite de blocs, un par Offre, faits de spans imbriqués : on lit donc ses morceaux
de texte un à un, dans l'ordre. Dans chaque bloc, le morceau `- AAAA-NNNNN` est la référence ; juste
avant viennent le contrat `(CDI)` (facultatif) et le titre ; juste après, l'entité (l'employeur : sa
société du groupe, c'est l'entreprise de l'Offre) et le lieu ; puis la description complète, ligne
par ligne, jusqu'à « Consulter cette description de poste », suivi du lien
`groupecreditagricole.jobs/fr/<slug>/<référence>/` (clé de Source `credit_agricole:<référence>`).
Le lien clôt le bloc ; une référence qui n'est pas celle du lien le rend illisible, et il est
ignoré. L'email ne donne pas de date de publication. Aucune Offre : `AucuneOffre`.

La description est l'annonce entière, pas un extrait : elle est gardée comme `texte` de l'Offre, que
l'Adéquation lit comme le texte complet (`OffreCanonique.texte_le_plus_long`).
"""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.ats.texte import normaliser_contrat
from assistant_emploi.collecte.vocabulaire import ChampsCollectes

_LIEN_D_OFFRE = re.compile(r"^/fr/[^/]+/(?P<reference>\d{4}-\d+)/?$")
_REFERENCE = re.compile(r"^-\s*(?P<reference>\d{4}-\d+)$")
_CONTRAT = re.compile(r"^\((?P<contrat>[^()]+)\)$")
_INVITATION = "Consulter cette description de poste"


def _propre(texte: str) -> str:
    return " ".join(texte.split())


class _Blocs(HTMLParser):
    """Les morceaux de texte de chaque Offre, dans l'ordre, clos par le lien de l'Offre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocs: list[tuple[str, str, list[str]]] = []
        """(URL sans paramètre, référence du lien, morceaux de texte du bloc)."""
        self._morceaux: list[str] = []
        self._lien: tuple[str, str] | None = None
        self._dans_lien = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        self._dans_lien, self._lien = True, None
        morceaux = urlsplit(dict(attrs).get("href") or "")
        if morceaux.hostname in {"groupecreditagricole.jobs", "www.groupecreditagricole.jobs"} and (
            m := _LIEN_D_OFFRE.match(morceaux.path)
        ):
            url = f"https://www.groupecreditagricole.jobs{morceaux.path.rstrip('/')}/"
            self._lien = (url, m["reference"])
            self.blocs.append((url, m["reference"], self._morceaux))
            self._morceaux = []  # le texte du lien (« référence titre ») n'est pas un morceau

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._dans_lien = False

    def handle_data(self, data: str) -> None:
        if not self._dans_lien and (morceau := _propre(data)):
            self._morceaux.append(morceau)


def _offre(url: str, reference: str, morceaux: list[str]) -> OffreVue | None:
    positions = [
        i
        for i, m in enumerate(morceaux)
        if (r := _REFERENCE.match(m)) and r["reference"] == reference
    ]
    if not positions or len(morceaux) < positions[0] + 3:
        return None
    i = positions[0]
    entre_parentheses = _CONTRAT.match(morceaux[i - 1]) if i else None
    debut = i - 1 if entre_parentheses else i
    contrat = normaliser_contrat(entre_parentheses["contrat"]) if entre_parentheses else None
    if debut == 0:
        return None
    description = [m for m in morceaux[i + 3 :] if not m.startswith(_INVITATION)]
    return OffreVue(
        titre=morceaux[debut - 1],
        entreprise=morceaux[i + 1],
        lieu=morceaux[i + 2],
        url=url,
        collectes=ChampsCollectes(contrat=None if contrat == "autre" else contrat),
        texte="\n".join(description) or None,
    )


def lire_credit_agricole(message: MessageAlerte) -> list[OffreVue]:
    blocs = _Blocs()
    blocs.feed(message.corps_html or "")
    blocs.close()
    offres = [
        o for url, reference, morceaux in blocs.blocs if (o := _offre(url, reference, morceaux))
    ]
    if not offres:
        raise AucuneOffre("aucune Offre Crédit Agricole dans l'email (gabarit changé ?)")
    return offres
