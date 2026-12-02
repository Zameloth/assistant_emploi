"""Texte brut d'une Offre d'ATS : HTML en texte, langue, télétravail, contrat, ville."""

import re
from html import unescape
from html.parser import HTMLParser

from assistant_emploi.collecte.ats.port import Langue, Teletravail
from assistant_emploi.collecte.vocabulaire import Contrat

_BLOCS = {"p", "div", "br", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}
_IGNORES = {"script", "style"}


class _Extracteur(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.morceaux: list[str] = []
        self._profondeur_ignoree = 0
        self._profondeur_item = 0

    def _saut(self) -> None:
        """Un saut de ligne ; dans un item de liste, jamais deux de suite (`<li><p>x</p></li>`)."""
        if self._profondeur_item and (
            not self.morceaux or self.morceaux[-1].endswith(("\n", "- "))
        ):
            return
        self.morceaux.append("\n")

    def handle_starttag(self, tag, attrs):
        if tag in _IGNORES:
            self._profondeur_ignoree += 1
        elif tag == "li":
            self._profondeur_item += 1
            self._saut()
            self.morceaux.append("- ")
        elif tag in _BLOCS:
            self._saut()

    def handle_endtag(self, tag):
        if tag in _IGNORES:
            self._profondeur_ignoree = max(0, self._profondeur_ignoree - 1)
        elif tag == "li":
            self._saut()
            self._profondeur_item = max(0, self._profondeur_item - 1)
        elif tag in _BLOCS:
            self._saut()

    def handle_data(self, data):
        if self._profondeur_ignoree:
            return
        debut_de_ligne = self.morceaux and self.morceaux[-1].endswith(("\n", "- "))
        if debut_de_ligne and not data.strip():
            return  # l'espacement du HTML entre deux balises
        self.morceaux.append(data)


def html_en_texte(html: str) -> str:
    """Le texte lisible d'un HTML, listes en tirets ; le contenu des scripts et styles saute."""
    extracteur = _Extracteur()
    extracteur.feed(html)
    extracteur.close()
    texte = "".join(extracteur.morceaux).replace("\xa0", " ")
    lignes = [re.sub(r"[ \t]+", " ", ligne).strip() for ligne in texte.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lignes)).strip()


def html_echappe_en_texte(contenu: str) -> str:
    """Greenhouse renvoie son HTML échappé (`&lt;p&gt;`) : on le déséchappe d'abord."""
    return html_en_texte(unescape(contenu))


_MOTS_FR = {
    "le", "la", "les", "des", "une", "un", "et", "de", "du", "pour", "avec", "vous", "nous",
    "dans", "est", "sur", "au", "aux", "en", "notre", "votre", "poste", "équipe", "ce", "ces",
    "que", "qui", "pas", "plus", "ou", "où", "sont", "être",
}  # fmt: skip
_MOTS_EN = {
    "the", "and", "of", "to", "for", "with", "you", "we", "our", "in", "is", "are", "will",
    "an", "your", "team", "role", "experience", "this", "that", "who", "have", "be", "on", "or",
}  # fmt: skip
_ELISION_FR = re.compile(r"\b(?:l|d|qu|n|j|c|m|t|s)['’]\w", re.IGNORECASE)


def detecter_langue(texte: str) -> Langue | None:
    """`fr` ou `en` d'après les mots courants ; `None` si le texte ne tranche pas."""
    minuscules = texte.lower()
    mots = re.findall(r"[a-zà-ÿ]+", minuscules)
    fr = sum(m in _MOTS_FR for m in mots) + len(_ELISION_FR.findall(minuscules))
    en = sum(m in _MOTS_EN for m in mots)
    if fr == en or max(fr, en) < 2:
        return None
    return "fr" if fr > en else "en"


# Une négation ou un « à distance » qui ne parle pas du travail ne doivent pas compter.
_NEGATIONS = re.compile(
    r"\b(?:pas de|sans|no|not|non|aucun)\s+(?:de\s+)?(?:full[- ])?(?:remote|télétravail|hybrid\w*)"
    r"|\b(?:formations?|cours|réunions?|webinaires?|entretiens?)\s+(?:à distance|en ligne)"
    r"|\bà distance\s+(?:de|des|avec)\b",
    re.IGNORECASE,
)
_LIEU_HYBRIDE = re.compile(r"hybrid|hybride", re.IGNORECASE)
_LIEU_COMPLET = re.compile(r"\bremote\b|télétravail|à distance|full remote", re.IGNORECASE)
_LIEU_SUR_SITE = re.compile(r"on-?site|sur site|présentiel", re.IGNORECASE)
# Dans le texte, seules les phrases explicites comptent : un texte d'entreprise parle souvent
# de « remote » ou de « à distance » sans que l'Offre le soit.
_TEXTE_HYBRIDE = re.compile(
    r"télétravail (?:hybride|partiel)|\bhybrid(?:e)? (?:work|working|role|model|mode|schedule)"
    r"|\bthis (?:is a |role is )hybrid|\d+ jours? (?:de télétravail|par semaine en télétravail)",
    re.IGNORECASE,
)
_TEXTE_COMPLET = re.compile(
    r"full[- ]remote|fully remote|100 ?% ?(?:remote|télétravail)|télétravail (?:complet|total)"
    r"|remote[- ]first|\bremote (?:position|role|job)\b",
    re.IGNORECASE,
)


def deduire_teletravail(
    *, lieu: str = "", intitule: str = "", texte: str = ""
) -> Teletravail | None:
    """Télétravail d'après le lieu et l'intitulé, ou une phrase explicite du texte.

    `None` si rien n'est explicite : un texte d'entreprise générique ne suffit pas.
    """
    court = _NEGATIONS.sub(" ", f"{lieu} {intitule}")
    long = _NEGATIONS.sub(" ", texte)
    if _LIEU_HYBRIDE.search(court) or _TEXTE_HYBRIDE.search(long):
        return "hybride"
    if _LIEU_COMPLET.search(court) or _TEXTE_COMPLET.search(long):
        return "full_remote"
    if _LIEU_SUR_SITE.search(court):
        return "sur_site"
    return None


def teletravail_depuis_libelle(libelle: str | None) -> Teletravail | None:
    """`remote`, `hybrid`, `onsite`… (Lever, Ashby) ; `None` pour toute autre valeur."""
    normalise = re.sub(r"[^a-z]", "", (libelle or "").lower())
    return {"remote": "full_remote", "hybrid": "hybride", "onsite": "sur_site"}.get(normalise)


def teletravail_depuis_drapeaux(
    *, remote: bool = False, hybrid: bool = False, on_site: bool = False
) -> Teletravail | None:
    """Les drapeaux booléens de SmartRecruiters et Recruitee ; le plus ouvert l'emporte."""
    if remote:
        return "full_remote"
    if hybrid:
        return "hybride"
    return "sur_site" if on_site else None


_TEMPS_DE_TRAVAIL = {"full", "part", "time", "fulltime", "parttime", "temps", "plein", "partiel"}
# Dans l'ordre : le premier motif trouvé l'emporte (« stage alternance » est un stage).
_CONTRATS: list[tuple[Contrat, set[str]]] = [
    ("contrat_pro", {"professionnalisation", "professionalization", "pro"}),
    ("alternance", {"alternance", "alternant", "alternante", "apprentissage", "apprenti",
                    "apprentice", "apprenticeship"}),
    ("stage", {"intern", "interns", "internship", "stage", "stagiaire"}),
    ("interim", {"interim", "intérim", "temp", "staffing"}),
    ("freelance", {"freelance", "contractor", "indépendant", "independant", "independent"}),
    ("cdd", {"cdd", "temporary", "fixed"}),
    ("cdi", {"cdi", "permanent", "permanente"}),
]  # fmt: skip


def normaliser_contrat(libelle: str | None) -> Contrat | None:
    """Contrat canonique (vocabulaire des Critères éliminatoires) ; `None` si ce n'en est pas un.

    Les mots sont comparés entiers (« International » n'est pas un stage). Un temps de travail
    (« Full-time ») n'est pas un contrat ; un libellé inconnu vaut `autre`.
    """
    mots = set(re.findall(r"[a-zà-ÿ]+", (libelle or "").lower()))
    if not mots or mots <= _TEMPS_DE_TRAVAIL:
        return None
    for contrat, motifs in _CONTRATS:
        if mots & motifs:
            return contrat
    return "autre"


_SEPARATEURS_DE_LIEUX = re.compile(r";|/|\||&|\+|\b(?:or|ou|and|et)\b|\boffice\b", re.IGNORECASE)
_PAS_UNE_VILLE = re.compile(
    r"remote|télétravail|hybrid|\d|\b(?:emea|europe|worldwide)\b", re.IGNORECASE
)
_PAYS = {"france", "fr", "united states", "usa", "us", "united kingdom", "uk"}


def extraire_ville(lieu: str) -> str | None:
    """La ville d'un lieu sans ambiguïté (« Paris, Île-de-France, France » → « Paris »).

    `None` pour un lieu à plusieurs valeurs, un « remote » ou un pays seul : mieux vaut
    ne rien mettre qu'une valeur qui fausserait la clé floue de déduplication.
    """
    if not lieu.strip() or _SEPARATEURS_DE_LIEUX.search(lieu):
        return None
    premier = lieu.split(",")[0].strip()
    if not premier or _PAS_UNE_VILLE.search(premier) or premier.lower() in _PAYS:
        return None
    return premier
