"""Les erreurs d'écriture du Dépôt emploi et leur statut HTTP, communs aux API qui l'écrivent."""

from assistant_emploi.depot.port import CandidatureInconnue, EcritureRefusee, EcrituresBloquees

STATUTS_DU_DEPOT: dict[type[Exception], int] = {
    CandidatureInconnue: 404,
    EcritureRefusee: 409,
    EcrituresBloquees: 503,
}
ERREURS_DU_DEPOT = tuple(STATUTS_DU_DEPOT)


def statut_de(erreur: Exception, statuts: dict[type[Exception], int]) -> int:
    """Le statut HTTP de l'erreur, sous-classes comprises."""
    return next(statut for type_, statut in statuts.items() if isinstance(erreur, type_))
