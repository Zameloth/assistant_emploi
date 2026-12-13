"""Texte brut d'une Offre d'ATS : HTML en texte, langue, télétravail, contrat, ville."""

import re
from html import unescape
from html.parser import HTMLParser

from assistant_emploi.collecte.ats.port import Teletravail
from assistant_emploi.collecte.vocabulaire import Contrat
from assistant_emploi.texte import sans_accents_minuscules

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
    *, hybrid: bool = False, on_site: bool = False
) -> Teletravail | None:
    """Les drapeaux `hybrid` et `on_site` de SmartRecruiters et Recruitee. Le drapeau `remote`
    (comme `telecommuting` ou `TELECOMMUTE`) n'est pas lu : il couvre aussi le télétravail partiel,
    donc ne prouve pas le « 100 % à distance » ; le texte, lu par le modèle, tranche."""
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
    ("freelance", {"freelance", "contractor", "indépendant", "independant", "independent",
                  "libérale", "liberale"}),
    ("cdd", {"cdd", "temporary", "fixed", "short"}),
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
    r"remote|télétravail|hybrid|[ée]tranger|\d|\b(?:emea|europe|worldwide)\b", re.IGNORECASE
)
_PAYS = {"france", "fr", "united states", "usa", "us", "united kingdom", "uk"}
_REGIONS = {
    "île-de-france",
    "ile-de-france",
    "hauts-de-seine",
    "seine-saint-denis",
    "val-de-marne",
    "val-d'oise",
    "yvelines",
    "essonne",
    "seine-et-marne",
}
"""La région et les départements d'Île-de-France, que « (75) » ou « - 92 » ne rend pas villes."""
_NUMERO_D_ARRONDISSEMENT = r"\d{1,2}(?:e|er|ème|eme|è)(?:\s+arr(?:ondissement|\.)?)?"
"""« 15e », « 1er », « 3eme », « 3è », « 16e arr. », « 2E ARRONDISSEMENT »."""
_ARRONDISSEMENT = re.compile(rf"\s+{_NUMERO_D_ARRONDISSEMENT}\s*$", re.IGNORECASE)
"""L'arrondissement qui suit la ville, sans département (« Paris 15e », « PARIS 2E ARRONDISSEMENT »,
alertes Orange)."""
_VILLE_ET_DEPARTEMENT = re.compile(
    rf"(?P<ville>[^\d,;/|()]+?)(?:\s+{_NUMERO_D_ARRONDISSEMENT})?"
    r"(?:\s+-\s+(?:\d{2,3}|2[AB])|\s*\((?:\d{2,3}|2[AB])\))",
    re.IGNORECASE,
)
"""« Ville [arrondissement] - département » (emails HelloWork : « Paris 15e - 75 ») ou
« Ville [arrondissement] (département) » (emails Indeed : « Paris 4e (75) »)."""


def extraire_ville(lieu: str) -> str | None:
    """La ville d'un lieu sans ambiguïté (« Paris, Île-de-France, France » → « Paris »).

    `None` pour un lieu à plusieurs valeurs, un « remote » ou un pays seul : mieux vaut
    ne rien mettre qu'une valeur qui fausserait la clé floue de déduplication. Un lieu
    « Ville [arrondissement] - département » ou « Ville [arrondissement] (département) »
    (« Paris 15e - 75 », « Paris 4e (75) ») donne la ville seule.
    """
    if m := _VILLE_ET_DEPARTEMENT.fullmatch(lieu.strip()):
        lieu = m["ville"]  # puis les mêmes garde-fous : « Remote - 75 » n'est pas une ville
    if not lieu.strip() or _SEPARATEURS_DE_LIEUX.search(lieu):
        return None
    premier = _ARRONDISSEMENT.sub("", lieu.split(",")[0]).strip()
    if not premier or _PAS_UNE_VILLE.search(premier) or premier.lower() in _PAYS | _REGIONS:
        return None
    return premier


_FRANCE = re.compile(r"\b(?:france|fr|francia|frankreich)\b")
_ETRANGER = re.compile(
    r"\b(?:"
    # pays, en anglais et en français
    r"united states|usa|us|u s|etats unis|america|canada|mexico|mexique|brazil|bresil|"
    r"argentina|chile|colombia|united kingdom|uk|great britain|england|royaume uni|"
    r"angleterre|scotland|ireland|irlande|germany|deutschland|allemagne|spain|espana|"
    r"espagne|portugal|italy|italia|italie|netherlands|pays bas|switzerland|suisse|"
    r"schweiz|austria|autriche|poland|pologne|sweden|suede|norway|norvege|denmark|"
    r"danemark|finland|finlande|estonia|czech republic|czechia|romania|roumanie|greece|"
    r"grece|turkey|turquie|israel|india|inde|china|chine|japan|japon|singapore|"
    r"singapour|australia|australie|new zealand|south africa|nigeria|kenya|egypt|"
    r"united arab emirates|uae|dubai|morocco|tunisia|"
    r"vietnam|philippines|indonesia|"
    r"korea|taiwan|hong kong|"
    # grandes villes, souvent données seules
    r"london|londres|manchester|edinburgh|dublin|berlin|munich|munchen|hamburg|frankfurt|"
    r"cologne|amsterdam|rotterdam|madrid|barcelona|barcelone|lisbon|lisbonne|porto|milan|"
    r"rome|zurich|geneva|lausanne|vienna|warsaw|varsovie|krakow|prague|"
    r"stockholm|oslo|copenhagen|helsinki|tallinn|bucharest|athens|tel aviv|bangalore|"
    r"bengaluru|mumbai|tokyo|sydney|melbourne|toronto|montreal|vancouver|new york|nyc|"
    r"san francisco|sf bay area|bay area|los angeles|seattle|boston|chicago|austin|denver|"
    r"atlanta|miami|washington dc|sao paulo|mexico city"
    r")\b"
)
_CODE_PAYS_OU_ETAT = re.compile(r",\s*([A-Z]{2})\s*$")
"""Un code pays (« Berlin, DE ») ou d'État américain (« Austin, TX ») en fin de lieu."""
_CODES_NEUTRES = {"FR", "EU"}


def lieu_hors_france(lieu: str) -> bool:
    """Vrai si le lieu est clairement hors de France, télétravail depuis l'étranger compris.

    Un lieu en France, ambigu (« Remote », « EMEA », « Europe ») ou vide n'est pas hors France :
    le Pré-tri tranchera. Un lieu multiple n'est hors France que si chacun de ses lieux l'est.
    """
    parties = [p for p in _SEPARATEURS_DE_LIEUX.split(lieu) if p and p.strip()]
    return bool(parties) and all(_partie_hors_france(p) for p in parties)


def _partie_hors_france(partie: str) -> bool:
    cle = " ".join(re.sub(r"[^a-z0-9]+", " ", sans_accents_minuscules(partie)).split())
    if _FRANCE.search(cle):
        return False
    if cle.startswith("etranger "):
        return True  # « étranger, Belgique » : le département 99 de France Travail
    code = _CODE_PAYS_OU_ETAT.search(partie.strip())
    if code and code.group(1) not in _CODES_NEUTRES:
        return True
    return bool(_ETRANGER.search(cle))
