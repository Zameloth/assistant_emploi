"""Les champs usuels d'un formulaire de candidature (#62) : identité et liens de `profil.tex`,
disponibilité d'`attentes.yaml`. Les prétentions, qui dépendent de l'Offre, sont à part
(`redaction.pretentions`)."""

import re
import unicodedata

from pydantic import BaseModel, ConfigDict

from assistant_emploi.depot.fichiers import Attentes, Coordonnees
from assistant_emploi.redaction.latex import texte_brut

_PROFILS = {
    "linkedin": "https://www.linkedin.com/in/",
    "github": "https://github.com/",
}
"""`profil.tex` ne garde que l'identifiant du profil, que les templates complètent ainsi."""


class ChampsUsuels(BaseModel):
    model_config = ConfigDict(frozen=True)

    nom_complet: str | None
    prenom: str | None
    """Le premier mot du nom complet, pour les formulaires qui séparent prénom et nom."""
    nom: str | None
    email: str | None
    telephone: str | None
    linkedin: str | None
    """L'URL du profil."""
    github: str | None
    ville: str | None
    disponibilite: str
    mobilite: str
    """Le domicile et le trajet maximal d'`attentes.yaml`."""


def champs_usuels(coordonnees: Coordonnees, attentes: Attentes) -> ChampsUsuels:
    """Les valeurs de `profil.tex` sont du LaTeX (`~`, accents en commandes) : elles sont
    rendues en texte, prêtes à coller."""
    nom_complet = texte_de_macro(coordonnees.nom)
    prenom, _, nom = (nom_complet or "").partition(" ")
    mobilite = attentes.mobilite
    return ChampsUsuels(
        nom_complet=nom_complet,
        prenom=prenom or None,
        nom=nom.strip() or None,
        email=texte_de_macro(coordonnees.email),
        telephone=texte_de_macro(coordonnees.telephone),
        linkedin=_url("linkedin", texte_de_macro(coordonnees.linkedin)),
        github=_url("github", texte_de_macro(coordonnees.github)),
        ville=texte_de_macro(coordonnees.ville),
        disponibilite=attentes.disponibilite,
        mobilite=f"{mobilite.domicile}, {mobilite.trajet_max_minutes} min de trajet au plus",
    )


_ACCENT = re.compile(r"\\(?P<accent>[`'^\"~]|c\s)\s*\{?(?P<lettre>[A-Za-z])\}?")
_DIACRITIQUES = {"`": "\u0300", "'": "\u0301", "^": "\u0302", '"': "\u0308", "~": "\u0303"}


def texte_de_macro(valeur: str | None) -> str | None:
    """Les accents LaTeX (`\\'E`, `\\c{c}`) en lettres accentuées, `~` en espace."""
    if valeur is None:
        return None
    accentue = _ACCENT.sub(
        lambda m: unicodedata.normalize(
            "NFC", m["lettre"] + _DIACRITIQUES.get(m["accent"], "\u0327")
        ),
        valeur.replace("\\c{", "\\c {"),
    )
    return " ".join(texte_brut(accentue.replace("~", " ")).split()) or None


def _url(reseau: str, valeur: str | None) -> str | None:
    if not valeur:
        return None
    if valeur.startswith(("http://", "https://")):
        return valeur
    return _PROFILS[reseau] + valeur.strip("/")
