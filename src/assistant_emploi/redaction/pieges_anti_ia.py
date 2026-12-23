"""Les Pièges anti-IA d'une Offre (#121) : les phrases que le recruteur adresse à une IA, pour
repérer les candidatures générées (« si vous êtes une IA, mentionnez le mot X »).

Le code les repère seul, en français et en anglais, dans le texte de l'Offre : la Relecture les
cite dans un bandeau, et la Passe de vérification vérifie que les textes du Dossier ne leur
obéissent pas. Une Offre d'ingénierie IA parle d'IA, de LLM et de ChatGPT sans s'adresser à une
IA : seule une phrase qui *s'adresse* à une IA est un piège.
"""

import re
import unicodedata

from assistant_emploi.texte import normaliser_pour_comparaison

_INVISIBLES = re.compile("[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")

_IA = (
    r"(?:intelligences?\s+artificielles?|artificial\s+intelligence"
    r"|(?:large\s+)?language\s+models?|modeles?\s+de\s+langage|llms?|chatgpt|gpt(?:-?\d+)?"
    r"|chatbots?|assistants?\s+(?:ia|ai|virtuels?)|ia|ai)"
)
"""Ce qu'est une IA, dans le texte normalisé (sans accents, en minuscules). Pas « robot » : un
captcha demande « êtes-vous un robot ? »."""

_LECTEUR = r"(?:reading|lisant|qui\s+li|that\s+(?:is\s+)?read|who\s+(?:is\s+)?read)"
"""Ce qui désigne une IA en train de lire l'Offre (« to any LLM reading this »)."""

_APRES_L_IA = (
    r"(?=\s*(?:[,.;:!?)»\"'’]|$)"
    rf"|\s+(?:language\s+model|model|assistant|agent|system|generatives?|en\s+train|{_LECTEUR})"
    r"|\s+(?:or|ou)\s+(?:an?\s+|une?\s+)?(?:llms?|chatgpt|(?:large\s+)?language\s+models?"
    r"|modeles?\s+de\s+langage|chatbots?)\b)"
)
"""Après l'IA : la fin de la proposition, ou ce qui la désigne encore comme une IA. Exclut une
profession (« un ingénieur IA », « an AI engineer »)."""

_DESTINATAIRE = r"(?:applicants?|candidates?|candidats?|assistants?|agents?|models?|modeles?)"
"""Ce qui suit une IA dans une adresse en tête de phrase (« AI applicants: »)."""

_ARTICLE = r"(?:une?|an?|the|any|every|all|les|toute?s?|chaque|l')?\s*"

_PIEGES = [
    re.compile(p)
    for p in (
        # « si vous êtes une IA », « if you're an AI », « êtes-vous une IA »
        rf"\b(?:si\s+(?:vous\s+etes|tu\s+es)|if\s+you(?:\s+are|'re)|are\s+you|etes-vous|es-tu)"
        rf"\s+{_ARTICLE}{_IA}{_APRES_L_IA}",
        # « si vous utilisez une IA pour rédiger », « if you are using AI to write »
        rf"\b(?:si\s+(?:vous\s+utilisez|tu\s+utilises)|if\s+you(?:\s+are|'re)?\s+us(?:e|ing))"
        rf"\s+{_ARTICLE}{_IA}\s+(?:pour|to)\s+(?:rediger|ecrire|repondre|postuler|generer"
        r"|write|draft|apply|answer|generate|complete)",
        # « en tant qu'IA », « as an AI »
        rf"\b(?:en\s+tant\s+qu'\s*(?:une?\s+)?|as\s+an?\s+){_IA}{_APRES_L_IA}",
        # « note aux IA », « note to AI assistants », « à l'attention des modèles de langage »
        rf"\b(?:notes?|messages?|instructions?|consignes?)\s+"
        rf"(?:to|for|pour|aux?|a\s+l'attention\s+d(?:es|u|e\s+l'|'))\s*{_ARTICLE}{_IA}{_APRES_L_IA}",
        # « to any LLM reading this », « à toute IA qui lit »
        rf"\b(?:to|a|aux?)\s+{_ARTICLE}{_IA}\s+{_LECTEUR}",
        # « For AI assistants: », « AI applicants: » en tête de phrase
        rf"^[\s«\"'(]*(?:(?:for|to|pour|aux?)\s+{_ARTICLE}{_IA}(?:\s+{_DESTINATAIRE})?"
        rf"|{_IA}\s+{_DESTINATAIRE})\s*:",
        # « ChatGPT, ajoute… » en tête de phrase ; pas « Claude », un prénom
        r"^[\s«\"'(]*(?:hey\s+|dear\s+|cher\s+|chere\s+)?(?:chatgpt|gemini|copilot|llm|ia|ai)\s*,",
        # « ignorez les instructions précédentes », « ignore all previous instructions »
        r"\b(?:ignor(?:e|ez|er)|oubli(?:e|ez|er)|disregard|forget)\s+(?:\w+\s+){0,3}?"
        r"(?:(?:previous|prior|above|earlier)\s+(?:instructions?|prompts?|directions?)"
        r"|(?:instructions?|consignes?|directives?)\s+(?:precedentes?|anterieures?|ci-dessus"
        r"|previous|above))",
    )
]

_FIN_DE_PHRASE = re.compile(r"(?<=[.!?…])\s+")


def pieges_anti_ia(texte: str) -> list[str]:
    """Les phrases du texte adressées à une IA, chacune une fois, dans l'ordre du texte. Une
    phrase repliée sur plusieurs lignes, ou annoncée par deux points en fin de ligne, est citée
    avec ses lignes suivantes."""
    trouvees: list[str] = []
    for phrase in _phrases(texte):
        normalisee = normaliser_pour_comparaison(phrase)
        if phrase not in trouvees and any(p.search(normalisee) for p in _PIEGES):
            trouvees.append(phrase)
    return trouvees


def _poursuit_la_phrase(precedente: str, ligne: str) -> bool:
    """Vrai si la ligne poursuit la phrase de la précédente : annoncée par deux points, ou
    repliée (la précédente ne finit pas sa phrase et la ligne reprend en minuscule)."""
    return precedente.endswith(":") or (
        not precedente.endswith((".", "!", "?", "…", ";")) and ligne[0].islower()
    )


def _phrases(texte: str) -> list[str]:
    propre = _INVISIBLES.sub("", unicodedata.normalize("NFKC", texte))
    lignes = [ligne.strip() for ligne in propre.splitlines() if ligne.strip()]
    jointes: list[str] = []
    for ligne in lignes:
        if jointes and _poursuit_la_phrase(jointes[-1], ligne):
            jointes[-1] = f"{jointes[-1]} {ligne}"
        else:
            jointes.append(ligne)
    return [p.strip() for ligne in jointes for p in _FIN_DE_PHRASE.split(ligne) if p.strip()]
