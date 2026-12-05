"""Les champs usuels d'un formulaire de candidature (#62) : identité et liens de `profil.tex`,
disponibilité d'`attentes.yaml`. Les prétentions, qui dépendent de l'Offre, sont à part
(`redaction.pretentions`)."""

from pydantic import BaseModel, ConfigDict

from assistant_emploi.depot.fichiers import Attentes, Coordonnees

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


def champs_usuels(coordonnees: Coordonnees, attentes: Attentes) -> ChampsUsuels:
    prenom, _, nom = (coordonnees.nom or "").strip().partition(" ")
    return ChampsUsuels(
        nom_complet=coordonnees.nom,
        prenom=prenom or None,
        nom=nom.strip() or None,
        email=coordonnees.email,
        telephone=coordonnees.telephone,
        linkedin=_url("linkedin", coordonnees.linkedin),
        github=_url("github", coordonnees.github),
        ville=coordonnees.ville,
        disponibilite=attentes.disponibilite,
    )


def _url(reseau: str, valeur: str | None) -> str | None:
    if not valeur:
        return None
    if valeur.startswith(("http://", "https://")):
        return valeur
    return _PROFILS[reseau] + valeur.strip("/")
