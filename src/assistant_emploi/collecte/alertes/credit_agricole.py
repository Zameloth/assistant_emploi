"""Le lecteur des alertes Crédit Agricole (`groupecreditagricole@profils.org`, Talentsoft).

L'email est une suite de blocs, un par Offre, faits de spans imbriqués : on lit donc ses morceaux
de texte un à un, dans l'ordre, en notant lesquels sont dans l'en-tête grisé du bloc (le span de
style `#595959`, qui porte l'entité puis le lieu). Dans chaque bloc, le morceau `- AAAA-NNNNN` est
la référence ; juste avant viennent le contrat `(CDI)` (facultatif) et le titre ; l'entité et le
lieu sont les morceaux de l'en-tête (un bloc sans lieu a un lieu vide : la description n'est jamais
prise pour lui) ; les autres morceaux, jusqu'à « Consulter cette description de poste », sont la
description. Le lien `groupecreditagricole.jobs/fr/<slug>/<référence>/` (reconnu par `analyser_url`,
clé de Source `credit_agricole:<référence>`) clôt le bloc ; un bloc dont la référence n'est pas
celle du lien, sans titre ou sans entité, est illisible : il est ignoré, et la lecture le signale
au journal, sans son contenu.

L'entreprise de l'Offre est la société de l'entité (« société - direction » donne « société ») :
un nom d'entreprise propre, pour les lettres et l'historique de candidature. La jonction par clé
floue avec une Offre vue ailleurs (LinkedIn, APEC) n'a en pratique pas lieu : le lieu est « France »
dans tous les emails, donc la ville reste vide, et seule l'Adéquation, qui lit le texte, situe le
poste.
L'email ne donne pas de date de publication. Aucune Offre lisible : `AucuneOffre`.

La description est celle que l'email porte pour le poste (sa complétude n'est pas vérifiée) : elle
est gardée comme `texte` de l'Offre, marqué partiel (`texte_partiel`) : la partie « profil
recherché » n'apparaît que dans 2 emails sur 7, et tout texte complet (ATS) lui est préféré.
"""

import logging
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

logger = logging.getLogger(__name__)

_REFERENCE = re.compile(r"^-\s*(?P<reference>\d{4}-\d+)$")
_CONTRAT = re.compile(r"^\((?P<contrat>[^()]+)\)$")
_INVITATION = "Consulter cette description de poste"
_EN_TETE = re.compile(r"(?:^|;)\s*color\s*:\s*#595959\b", re.IGNORECASE)
"""La déclaration `color` du style de l'en-tête (pas `background-color` ni `border-color`)."""
_IGNORES = {"style", "script"}


def _propre(texte: str) -> str:
    return " ".join(texte.split())


class _Morceau:
    def __init__(self, texte: str, en_tete: bool) -> None:
        self.texte = texte
        self.en_tete = en_tete


class _Blocs(HTMLParser):
    """Les morceaux de texte de chaque Offre, dans l'ordre, clos par le lien de l'Offre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocs: list[tuple[str, str, list[_Morceau]]] = []
        """(URL sans paramètre, référence du lien, morceaux de texte du bloc)."""
        self._morceaux: list[_Morceau] = []
        self._dans_lien = False
        self._ignore = 0
        self._spans: list[bool] = []
        """Pour chaque `span` ouvert, s'il est un en-tête."""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributs = dict(attrs)
        if tag in _IGNORES:
            self._ignore += 1
        elif tag == "span":
            self._spans.append(bool(_EN_TETE.search(attributs.get("style") or "")))
        elif tag == "a":
            self._dans_lien = True
            adresse = urlsplit(attributs.get("href") or "")
            url = (
                f"https://{adresse.hostname}{adresse.path.rstrip('/')}/" if adresse.hostname else ""
            )
            reference = analyser_url(url) if url else None
            if reference is not None and reference.source == "credit_agricole":
                self.blocs.append((url, reference.id_source or "", self._morceaux))
                self._morceaux = []  # le texte du lien (« référence titre ») n'est pas un morceau

    def handle_endtag(self, tag: str) -> None:
        if tag in _IGNORES:
            self._ignore = max(0, self._ignore - 1)
        elif tag == "span" and self._spans:
            self._spans.pop()
        elif tag == "a":
            self._dans_lien = False

    def handle_data(self, data: str) -> None:
        if not self._dans_lien and not self._ignore and (texte := _propre(data)):
            self._morceaux.append(_Morceau(texte, any(self._spans)))


def _societe(entite: str) -> str:
    """« société - direction » donne « société »."""
    return entite.split(" - ")[0].strip()


def _offre(url: str, reference: str, morceaux: list[_Morceau]) -> OffreVue | None:
    positions = [
        i
        for i, m in enumerate(morceaux)
        if not m.en_tete and (r := _REFERENCE.match(m.texte)) and r["reference"] == reference
    ]
    if not positions:
        return None
    i = positions[0]
    avant = [m.texte for m in morceaux[:i] if not m.en_tete]
    entre_parentheses = _CONTRAT.match(avant[-1]) if avant else None
    if entre_parentheses:
        avant.pop()
    contrat = normaliser_contrat(entre_parentheses["contrat"]) if entre_parentheses else None
    apres = morceaux[i + 1 :]
    en_tete = [m.texte for m in apres if m.en_tete]
    description = [m.texte for m in apres if not m.en_tete and not m.texte.startswith(_INVITATION)]
    if not avant or not en_tete:
        return None
    texte = "\n".join(description) or None
    return OffreVue(
        titre=avant[-1],
        entreprise=_societe(en_tete[0]),
        lieu=en_tete[1] if len(en_tete) > 1 else "",
        url=url,
        collectes=ChampsCollectes(contrat=None if contrat == "autre" else contrat),
        texte=texte,
        texte_partiel=texte is not None,  # complète pour 2 emails sur 7 : partielle jusqu'à preuve
    )


def lire_credit_agricole(message: MessageAlerte) -> CartesLues:
    blocs = _Blocs()
    blocs.feed(message.corps_html or "")
    blocs.close()
    offres = [
        o for url, reference, morceaux in blocs.blocs if (o := _offre(url, reference, morceaux))
    ]
    if ignores := len(blocs.blocs) - len(offres):
        # Sans le contenu des blocs : seulement leur nombre.
        logger.warning(
            "Alerte Crédit Agricole : %s bloc%s ignoré%s (gabarit changé ?)",
            ignores,
            "s" if ignores > 1 else "",
            "s" if ignores > 1 else "",
        )
    if not offres:
        raise AucuneOffre("aucune Offre Crédit Agricole dans l'email (gabarit changé ?)")
    return CartesLues(offres, ignores)
