"""Les erreurs d'écriture du Dépôt emploi et leur statut HTTP, communs aux API qui l'écrivent."""

from fastapi import HTTPException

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


def erreur_http(
    erreur: Exception, statuts: dict[type[Exception], int] = STATUTS_DU_DEPOT
) -> HTTPException:
    """L'erreur en réponse HTTP : son statut (`statuts`) et son message."""
    return HTTPException(statut_de(erreur, statuts), str(erreur))
