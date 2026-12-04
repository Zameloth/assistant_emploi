"""Vocabulaire fermé des champs d'une Offre, partagé par la collecte et l'Adéquation."""

from typing import Literal

Contrat = Literal[
    "cdi", "cdd", "contrat_pro", "freelance", "interim", "stage", "alternance", "autre"
]
"""Le vocabulaire fermé des contrats ; `alternance` couvre aussi l'apprentissage."""

Teletravail = Literal["sur_site", "hybride", "full_remote"]
"""Mode de travail ; `full_remote` reprend le vocabulaire de `attentes.yaml`."""

_LIBELLES_CONTRAT: dict[Contrat, str] = {
    "cdi": "CDI",
    "cdd": "CDD",
    "contrat_pro": "contrat pro",
    "freelance": "freelance",
    "interim": "intérim",
    "stage": "stage",
    "alternance": "alternance",
    "autre": "autre contrat",
}


def libelle_contrat(contrat: Contrat | None) -> str:
    """Le contrat tel qu'on le lit dans une notification (« CDI ») ; « contrat inconnu » s'il
    manque."""
    return _LIBELLES_CONTRAT[contrat] if contrat else "contrat inconnu"
