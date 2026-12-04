"""Le filtre déterministe : écarte avant tout LLM les pubs Proton et les expéditeurs connus sans
intérêt. Il ne s'applique qu'à la boîte de réception.

Une entrée est une adresse complète, un domaine (lui et ses sous-domaines) ou `*.domaine`
(ses seuls sous-domaines). Les adresses personnelles Proton (`quelqu-un@proton.me`) ne sont pas
écartées, des recruteurs s'en servent ; Proton écrit depuis des sous-domaines (`*.proton.me`).
"""

# Les adresses d'envoi de Proton, d'après sa page officielle sur l'hameçonnage
# (https://protonvpn.com/support/phishing) : les sous-domaines de proton.me (news, offers,
# notify, mail, verify…), `contact@proton.me` sur le domaine nu, et news., offer. et notify. de
# protonvpn.com. Aucune source ne cite d'envoi depuis protonmail.com.

from dataclasses import dataclass

EXPEDITEURS_PROTON = (
    "*.proton.me",
    "contact@proton.me",
    "news.protonvpn.com",
    "offer.protonvpn.com",
    "notify.protonvpn.com",
)
MOTIF_EXPEDITEUR_ECARTE = "expéditeur écarté"


def _correspond(entree: str, adresse: str) -> bool:
    domaine = adresse.rpartition("@")[2]
    if "@" in entree:
        return adresse == entree
    if entree.startswith("*."):
        return domaine.endswith(entree[1:])
    return domaine == entree or domaine.endswith("." + entree)


@dataclass(frozen=True)
class Filtre:
    expediteurs_ecartes: tuple[str, ...] = ()
    """Les expéditeurs connus sans intérêt, en plus de ceux de Proton."""

    def motif_d_ecart(self, expediteur: str) -> str | None:
        """Pourquoi ce message est écarté, ou `None` s'il est gardé."""
        entrees = (*EXPEDITEURS_PROTON, *self.expediteurs_ecartes)
        if any(_correspond(entree.strip().lower(), expediteur.lower()) for entree in entrees):
            return MOTIF_EXPEDITEUR_ECARTE
        return None
