"""Le repérage des candidates aux pièges du Protocole d'évaluation du matching (#108), sans LLM.

Une aide pour ne pas relire tout le golden set : les règles signalent les Offres dont le texte
porte un indice d'un piège, et l'utilisateur coche. Un piège concerne le texte de l'Offre, pas le
jugement du modèle : rien ici ne lit une Adéquation.
"""

import re
from typing import get_args

from assistant_emploi.depot.fichiers import Piege
from assistant_emploi.texte import normaliser_pour_comparaison

_ANNEES = r"(?:ans?|ann[ée]es?|years?)\b"

_FOURCHETTE = re.compile(
    rf"(?<!\d)\d{{1,2}}\s*(?:{_ANNEES}\s*)?(?:à|a|-|–|—|/|to)\s*\d{{1,2}}(?!\d)\s*\+?\s*{_ANNEES}"
    rf"|\bentre\s+\d{{1,2}}\s+et\s+\d{{1,2}}\s*{_ANNEES}",
    re.IGNORECASE,
)

_SENIORITE = re.compile(r"\bs[ée]nior(?:s|ité)?\b|\bconfirmée?s?\b", re.IGNORECASE)
_NOMBRE = r"(?:\d{1,2}|un|deux|trois|quatre|cinq|six|sept|huit|neuf|dix)"
_NOMBRE_D_ANNEES = re.compile(rf"(?<!\d){_NOMBRE}\s*\+?\s*{_ANNEES}", re.IGNORECASE)
_AGE_DE_L_ENTREPRISE = re.compile(
    rf"\b(?:il\s+y\s+a|depuis)\s+(?:plus\s+de\s+)?{_NOMBRE}\s*{_ANNEES}", re.IGNORECASE
)
"""« créée il y a 20 ans », « leader depuis 10 ans » : un âge, pas une expérience exigée."""

_FULL_REMOTE = (
    r"full[\s-]?remote|fully\s+remote|100\s*%\s*(?:remote|t[ée]l[ée]travail|à\s+distance)"
    r"|t[ée]l[ée]travail\s+(?:complet|total|intégral|à\s+100\s*%)"
    r"|entièrement\s+(?:à\s+distance|en\s+t[ée]l[ée]travail)"
)
_REMOTE = re.compile(_FULL_REMOTE, re.IGNORECASE)
_REMOTE_NIE = re.compile(
    rf"\b(?:pas\s+de|pas\s+en|sans|no|non|aucun)\s+(?:{_FULL_REMOTE})"
    rf"|(?:{_FULL_REMOTE})\s+(?:n['’]est\s+pas|ne\s+\w+\s+pas|non\b|impossible|exclu)",
    re.IGNORECASE,
)

_IDF = re.compile(
    r"\bparis\b|ile[\s-]de[\s-]france|\bidf\b|hauts[\s-]de[\s-]seine|seine[\s-]saint[\s-]denis"
    r"|val[\s-]de[\s-]marne|val[\s-]d'oise|yvelines|essonne|seine[\s-]et[\s-]marne"
    r"|\((?:75|77|78|91|92|93|94|95)\)|-\s*(?:75|77|78|91|92|93|94|95)\b"
    r"|\b(?:75|77|78|91|92|93|94|95)\d{3}\b"
    r"|la defense|boulogne|issy|saint[\s-]denis|nanterre|courbevoie|puteaux|levallois|neuilly"
    r"|montrouge|saclay|massy|versailles|velizy|rueil|clichy|saint[\s-]ouen|ivry|vincennes"
    r"|montreuil|cergy|evry|creteil|palaiseau|guyancourt|saint[\s-]quentin[\s-]en[\s-]yvelines"
    r"|malakoff|chatillon|gennevilliers|suresnes|charenton|pantin|arcueil|gentilly|villejuif"
    r"|orsay|les ulis|nogent|meudon|sevres|saint[\s-]cloud|colombes|asnieres|bagnolet"
    r"|aubervilliers|noisy|marne[\s-]la[\s-]vallee|roissy"
)
"""La région, ses départements et ses principales communes, sur un lieu normalisé."""
_PAS_UN_LIEU = re.compile(
    r"\b(?:full|fully|remote|teletravail|distance|hybride?|hybrid|france|fr|depuis|toute?|"
    r"partout|en|a|sur|site|de|du|la|le|les|europe|emea|monde|worldwide|international|"
    r"entiere?)\b|[^a-z]"
)

_INDICE_DE_CLIENT = (
    r"(?i:pour\s+le\s+compte\s+d(?:e\s+|['’]\s*)"
    r"|(?:notre|un)\s+client(?:\s+final)?"
    r"|(?:l['’]un|un|une)\s+de\s+nos\s+clients"
    r"|client\s+final"
    r"|(?:mission|r[ée]gie)(?:\s+\w+)?\s+chez\s+)"
)
_MOTS_NON_NOMS = (
    "Un|Une|Le|La|Les|L|Des|Du|De|Notre|Nos|Votre|Vos|Ce|Cette|Ces|Son|Sa|Ses|Il|Elle|Ils"
    "|Elles|Vous|Nous|On|Dans|En|Au|Aux|Pour|Avec|Sur|Chez|Et|Ou|Mais|Grands?|Groupes?"
)
_CLIENT_NOMME = re.compile(
    rf"{_INDICE_DE_CLIENT}[ \t,:(–-]*(?:(?i:la|le|les)[ \t]+|(?i:l)['’])?"
    rf"(?!(?:{_MOTS_NON_NOMS})\b)[A-ZÀ-Ý][\w&’'-]*(?:[ \t]+[A-ZÀ-Ý][\w&’'-]*)*"
)


def reperer_pieges(texte: str, lieu: str = "") -> dict[Piege, str]:
    """Les pièges dont `texte` (intitulé compris, s'il y est) porte un indice, dans l'ordre du
    Protocole, avec l'extrait qui l'a fait repérer. `lieu` est le lieu de l'Offre : un full
    remote n'est candidat que si son lieu est connu et hors Île-de-France."""
    indices: dict[Piege, str] = {}
    if trouve := _CLIENT_NOMME.search(texte):
        indices["esn_client_final"] = _extrait(trouve.group())
    if trouve := _FOURCHETTE.search(texte):
        indices["fourchette_experience"] = _extrait(trouve.group())
    if (trouve := _REMOTE.search(_REMOTE_NIE.sub(" ", texte))) and _hors_ile_de_france(lieu):
        indices["full_remote_hors_idf"] = f"{_extrait(trouve.group())} · {lieu.strip()}"
    sans_age = _AGE_DE_L_ENTREPRISE.sub(" ", texte)
    if (trouve := _SENIORITE.search(texte)) and not _NOMBRE_D_ANNEES.search(sans_age):
        indices["senior_sans_chiffre"] = _extrait(trouve.group())
    return {piege: indices[piege] for piege in get_args(Piege) if piege in indices}


def _hors_ile_de_france(lieu: str) -> bool:
    """Vrai si le lieu nomme un endroit, et pas en Île-de-France (« Remote » ou « France » seuls
    ne disent rien)."""
    normalise = normaliser_pour_comparaison(lieu)
    if _IDF.search(normalise):
        return False
    return bool(_PAS_UN_LIEU.sub("", normalise))


def _extrait(correspondance: str) -> str:
    return " ".join(correspondance.split())
