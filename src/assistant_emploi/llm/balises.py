"""Le contenu tiers des messages (#121) : le texte d'une Offre, d'une page, d'un email, entouré
de balises explicites (`<offre>…</offre>`) que les prompts désignent comme des données, jamais
des instructions."""

import re

from assistant_emploi.llm.pseudonymes import en_clair


def baliser(nom: str, contenu: str) -> str:
    """Le contenu entre `<nom>` et `</nom>`. Une balise du même nom glissée dans le contenu est
    retirée d'abord : elle ne peut ni fermer la balise avant la fin, ni en ouvrir une autre."""
    glissees = re.compile(rf"<\s*/?\s*{re.escape(nom)}\s*>", re.IGNORECASE)
    return f"<{nom}>\n{glissees.sub('', contenu)}\n</{nom}>"


def baliser_offre(texte: str) -> str:
    """Le texte d'une Offre, entre `<offre>` et `</offre>`. Une Offre n'est pas un Profil
    (`en_clair`) : seul son recruteur y est masqué (#120)."""
    return baliser("offre", en_clair(texte))
