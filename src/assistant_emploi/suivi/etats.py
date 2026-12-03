"""Machine à états de la Candidature : une fonction pure, sans fichier ni base.

Les événements datés (Relance, Entretien, accusé de réception, profil transmis…) ne sont pas des
états : ils s'ajoutent au journal sans passer par ici.
"""

from assistant_emploi.depot.fichiers import EtatCandidature
from assistant_emploi.depot.port import EcritureRefusee


class TransitionRefusee(EcritureRefusee):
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
