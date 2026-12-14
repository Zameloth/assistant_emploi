"""Ce qui distingue une passe de la campagne des autres dans Langfuse : de quoi comparer les
expériences. Une seule définition, partagée par les traces, les runs et le rapport."""

from dataclasses import dataclass

from assistant_emploi.adequation.agents import PromptsAdequation
from assistant_emploi.config import Settings
from assistant_emploi.llm import Etage


def _avec_hebergeur(modele: str, fournisseurs: list[str] | None) -> str:
    """Le modèle et ses hébergeurs imposés (`modele@hebergeur`, l'écriture du bake-off) : un
    même modèle servi par deux hébergeurs fait deux expériences distinctes."""
    return f"{modele}@{','.join(fournisseurs)}" if fournisseurs else modele


@dataclass(frozen=True)
class Marqueurs:
    """Le prompt, le modèle et l'effort de raisonnement de chacune des deux passes du pipeline :
    le Pré-tri (étage triage) et l'Adéquation complète (étage `LLM_ETAGE_ADEQUATION`)."""

    version_prompt_pre_tri: str
    modele_pre_tri: str
    effort_pre_tri: str
    version_prompt_adequation: str
    modele_adequation: str
    effort_adequation: str

    @classmethod
    def depuis_reglages(
        cls, reglages: Settings, prompts: PromptsAdequation | None = None
    ) -> "Marqueurs":
        prompts = prompts or PromptsAdequation.par_defaut()
        modele_triage = _avec_hebergeur(
            reglages.llm_modele_triage, reglages.llm_fournisseurs_triage
        )
        if Etage(reglages.llm_etage_adequation) == Etage.TRIAGE:
            modele_adequation = modele_triage
            effort_adequation = reglages.llm_effort_triage
        else:
            modele_adequation = _avec_hebergeur(
                reglages.llm_modele_redaction, reglages.llm_fournisseurs_redaction
            )
            effort_adequation = reglages.llm_effort_redaction
        # L'effort propre de l'Adéquation complète l'emporte sur celui de son étage.
        effort_adequation = reglages.llm_effort_adequation or effort_adequation
        return cls(
            version_prompt_pre_tri=prompts.pre_tri.version,
            modele_pre_tri=modele_triage,
            effort_pre_tri=reglages.llm_effort_triage,
            version_prompt_adequation=prompts.complete.version,
            modele_adequation=modele_adequation,
            effort_adequation=effort_adequation,
        )

    def metadonnees(self) -> dict[str, str]:
        """Les métadonnées de trace et d'expérience : un seul nom par concept."""
        return {
            "version_prompt_pre_tri": self.version_prompt_pre_tri,
            "modele_pre_tri": self.modele_pre_tri,
            "effort_pre_tri": self.effort_pre_tri,
            "version_prompt_adequation": self.version_prompt_adequation,
            "modele_adequation": self.modele_adequation,
            "effort_adequation": self.effort_adequation,
        }

    def tags(self) -> list[str]:
        versions = dict.fromkeys((self.version_prompt_pre_tri, self.version_prompt_adequation))
        return [
            "campagne-matching",
            f"modele-pre-tri:{self.modele_pre_tri}",
            f"effort-pre-tri:{self.effort_pre_tri}",
            f"modele-adequation:{self.modele_adequation}",
            f"effort-adequation:{self.effort_adequation}",
            f"prompt:{'+'.join(versions)}",
        ]

    def nom_du_run(self, prefixe: str, repetition: int | None = None) -> str:
        """Le nom du run Langfuse (et de l'expérience) d'une passe : le préfixe de la campagne,
        les deux modèles et efforts, puis la répétition d'un bake-off."""
        nom = (
            f"{prefixe}-pretri-{self.modele_pre_tri}-{self.effort_pre_tri}"
            f"-adeq-{self.modele_adequation}-{self.effort_adequation}"
        )
        return nom if repetition is None else f"{nom}-r{repetition}"
