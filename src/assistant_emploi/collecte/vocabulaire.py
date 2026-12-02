"""Vocabulaire fermé des champs d'une Offre, partagé par la collecte et l'Adéquation."""

from typing import Literal

Contrat = Literal[
    "cdi", "cdd", "contrat_pro", "freelance", "interim", "stage", "alternance", "autre"
]
"""Le vocabulaire fermé des contrats ; `alternance` couvre aussi l'apprentissage."""

Teletravail = Literal["sur_site", "hybride", "full_remote"]
"""Mode de travail ; `full_remote` reprend le vocabulaire de `attentes.yaml`."""
