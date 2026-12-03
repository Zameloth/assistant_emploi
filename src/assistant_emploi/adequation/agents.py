"""Les deux agents de l'Adéquation : leurs prompts versionnés et leurs sorties typées."""

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from assistant_emploi.adequation.contexte import Contexte
from assistant_emploi.adequation.criteres import ChampsExtraits
from assistant_emploi.adequation.score import Appreciation, Verdict
from assistant_emploi.collecte.ats.port import Langue
from assistant_emploi.llm import Prompt

DOSSIER_PROMPTS = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class PromptsAdequation:
    """Les prompts des deux passes ; l'évaluation (#9) peut en comparer d'autres versions."""

    pre_tri: Prompt
    complete: Prompt

    @classmethod
    def par_defaut(cls) -> "PromptsAdequation":
        return cls(
            pre_tri=Prompt.charger(DOSSIER_PROMPTS / "pre_tri.v1.md"),
            complete=Prompt.charger(DOSSIER_PROMPTS / "adequation_complete.v1.md"),
        )


class SortiePreTri(ChampsExtraits):
    estimation: int = Field(ge=0, le=100, description="Intérêt estimé de l'Offre, sur 0–100.")


CRITERES_DU_LLM = (
    "nature_technique",
    "ambition",
    "stack",
    "seniorite",
    "type_employeur",
    "trajet",
)
"""Les Critères pondérés que juge le LLM ; le contrat et la langue sont notés par le code."""


class CitationFicheProjet(BaseModel):
    fiche_projet: str = Field(description="L'identifiant de la Fiche projet citée.")
    extrait: str = Field(description="Un extrait recopié mot pour mot de la Fiche projet.")


class AppreciationCritere(BaseModel):
    """L'Appréciation d'un Critère pondéré par le LLM, justifiée et citée."""

    appreciation: Appreciation
    justification: str
    citations_offre: list[str] = Field(
        default_factory=list, description="Des extraits recopiés mot pour mot de l'Offre."
    )
    citations_fiches_projet: list[CitationFicheProjet] = Field(default_factory=list)


class SortieAdequation(BaseModel):
    champs: ChampsExtraits
    nature_technique: AppreciationCritere
    ambition: AppreciationCritere
    stack: AppreciationCritere
    seniorite: AppreciationCritere
    type_employeur: AppreciationCritere
    trajet: AppreciationCritere
    verdict: Verdict
    condition: str | None = Field(
        default=None, description="La condition d'un Verdict « postuler_sous_condition »."
    )
    synthese: str

    def criteres(self) -> dict[str, AppreciationCritere]:
        return {nom: getattr(self, nom) for nom in CRITERES_DU_LLM}


def variables_pre_tri(contexte: Contexte) -> dict[str, str]:
    return {"attentes": _attentes(contexte), "profil": contexte.profil("fr")}


def variables_complete(contexte: Contexte, langue: Langue | None) -> dict[str, str]:
    fiches_projet = "\n\n".join(
        f"### Fiche projet `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"
        for fiche in contexte.fiches_projet
    )
    return {
        "attentes": _attentes(contexte),
        "profil": contexte.profil(langue),
        "fiches_projet": fiches_projet,
    }


def _attentes(contexte: Contexte) -> str:
    """Ce que le LLM doit savoir des Attentes ; les poids et le seuil restent au code."""
    attentes = contexte.attentes.model_dump(
        mode="json", include={"criteres_eliminatoires", "mobilite"}
    )
    return yaml.safe_dump(attentes, allow_unicode=True, sort_keys=False).strip()
