"""Machine à états de la Candidature : une fonction pure, sans fichier ni base.

Les événements datés (Relance, Entretien, accusé de réception, profil transmis…) ne sont pas des
états : ils s'ajoutent au journal sans passer par ici.
"""

from typing import Any, Literal, get_args

EtatAvantEnvoi = Literal["en_preparation", "prete"]
IssueAvantEnvoi = Literal["abandonnee"]
Issue = IssueAvantEnvoi | Literal["acceptee", "refusee", "declinee", "sans_reponse"]
"""La fin d'une Candidature (GLOSSARY.md)."""
EtatCandidature = EtatAvantEnvoi | Literal["envoyee", "en_entretien", "offre_recue"] | Issue
"""Les états d'une Candidature (GLOSSARY.md) ; chaque Entretien est un événement daté du
journal, et « en entretien » l'étape où la Candidature se trouve à partir du premier."""


def valeurs(literal: Any) -> frozenset[str]:
    """Les valeurs d'un Literal, ou d'une union de Literal."""
    return frozenset(v for a in get_args(literal) for v in (valeurs(a) if get_args(a) else {a}))


ETATS_CANDIDATURE = valeurs(EtatCandidature)

LIBELLES_ETAT: dict[EtatCandidature, str] = {
    "en_preparation": "En préparation",
    "prete": "Prête",
    "envoyee": "Envoyée",
    "en_entretien": "En entretien",
    "offre_recue": "Offre reçue",
    "abandonnee": "Abandonnée",
    "acceptee": "Acceptée",
    "refusee": "Refusée",
    "declinee": "Déclinée",
    "sans_reponse": "Sans réponse",
}
"""Les libellés des États (ceux de la SPA, `LIBELLES_ETAT` de `candidatures/libelles.ts`) ; un
état et une Issue y ont chacun le leur."""


class TransitionRefusee(ValueError):
    """La Candidature ne peut pas passer de son état à l'état demandé."""


TRANSITIONS: dict[EtatCandidature, frozenset[EtatCandidature]] = {
    "en_preparation": frozenset({"prete", "abandonnee"}),
    "prete": frozenset({"envoyee", "abandonnee"}),
    "envoyee": frozenset({"en_entretien", "refusee", "declinee", "sans_reponse"}),
    "en_entretien": frozenset({"offre_recue", "refusee", "declinee", "sans_reponse"}),
    "offre_recue": frozenset({"acceptee", "declinee"}),
    # Seule Issue réouvrable : un email tardif (Entretien proposé ou refus).
    "sans_reponse": frozenset({"en_entretien", "refusee"}),
}
"""Les transitions permises ; une Issue absente de la table est définitive."""


def appliquer_transition(depuis: EtatCandidature, vers: EtatCandidature) -> EtatCandidature:
    """L'état atteint ; lève `TransitionRefusee` si la transition n'est pas permise."""
    if vers not in TRANSITIONS.get(depuis, frozenset()):
        raise TransitionRefusee(f"une Candidature « {depuis} » ne peut pas passer à « {vers} »")
    return vers


ETATS_OUVERTS: tuple[EtatCandidature, ...] = ("envoyee", "en_entretien", "sans_reponse")
"""Les états où un email de l'employeur a encore un sens : l'Envoi est fait, l'Issue n'est pas
définitive (« sans réponse » se rouvre)."""

ISSUES = valeurs(Issue)
"""Les états qui sont une Issue : la Candidature est close."""


def message_formulaire_clos(dossier: str, etat: str) -> str:
    """Le refus d'une écriture dans le formulaire (Questions, Réponses) après l'Issue."""
    return (
        f"la Candidature {dossier} a atteint son Issue ({etat}) : ses Questions de formulaire "
        "sont closes"
    )
