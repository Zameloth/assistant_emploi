"""Vocabulaire fermé des champs d'une Offre et de ses Sources, partagé par la collecte et
l'Adéquation."""

from dataclasses import dataclass, fields
from typing import Literal

SOURCES_GENERALISTES = ("francetravail", "hellowork", "indeed", "linkedin", "wttj")
"""Les Sources qui publient les Offres de toutes les entreprises ; une autre Source est un ATS, le
site d'une entreprise ou `SOURCE_MANUELLE`."""

SOURCE_MANUELLE = "manuel"
"""La Source d'une Offre saisie à la main, quand son URL n'en révèle aucune."""

SOURCE_SITE_CARRIERE = "site_carriere"
"""La Source d'une page d'entreprise que l'utilisateur a rattachée à une Offre (#152), quand son URL
ne révèle ni ATS ni Source connue."""

Contrat = Literal[
    "cdi", "cdd", "contrat_pro", "freelance", "interim", "stage", "alternance", "autre"
]
"""Le vocabulaire fermé des contrats ; `alternance` couvre aussi l'apprentissage."""

Mention = Literal["recrutement_actif", "candidature_simplifiee"]
"""Ce qu'un email d'alerte dit de l'Offre en plus de ses champs, gardé sur l'Apparition :
`candidature_simplifiee` annonce que l'Envoi passera par la vue Envoi (formulaire de la Source)."""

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


def libelle(valeur: Contrat | Teletravail) -> str:
    """La valeur du vocabulaire, lisible dans un prompt ou un motif (« full remote »)."""
    return valeur.replace("_", " ")


@dataclass(frozen=True)
class ChampsCollectes:
    """Le contrat et le télétravail d'une Offre tels que la collecte les a trouvés ; `None` veut
    dire « inconnu », et un champ inconnu n'écarte jamais l'Offre."""

    contrat: Contrat | None = None
    teletravail: Teletravail | None = None

    def completer(self, autres: "ChampsCollectes") -> "ChampsCollectes":
        """Ces champs, comblés par ceux de `autres` là où ils sont inconnus : une valeur connue
        l'emporte toujours. C'est l'unique expression de cette règle (déduplication, Adéquation,
        rédaction)."""
        return ChampsCollectes(
            **{f.name: getattr(self, f.name) or getattr(autres, f.name) for f in fields(self)}
        )


INCONNUS = ChampsCollectes()
"""Rien n'est connu : le contrat et le télétravail restent à trouver."""
