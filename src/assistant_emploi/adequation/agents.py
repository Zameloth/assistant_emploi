"""Les deux agents de l'Adéquation : leurs prompts versionnés et leurs sorties typées."""

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from assistant_emploi.adequation.contexte import Contexte
from assistant_emploi.adequation.score import Appreciation, Verdict
from assistant_emploi.collecte.ats.port import Langue
from assistant_emploi.collecte.vocabulaire import Contrat, Teletravail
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


class ChampsExtraits(BaseModel):
    """Les Champs de l'Offre que le LLM extrait ; `None` veut dire « inconnu »."""

    contrat: Contrat | None = None
    teletravail: Teletravail | None = None
    region: str | None = Field(default=None, description="La région française du poste.")
    experience_min_ans: float | None = Field(
        default=None,
        description="L'expérience minimale exigée, en années (minimum d'une fourchette).",
    )


class SortiePreTri(ChampsExtraits):
    estimation: int = Field(ge=0, le=100, description="Intérêt estimé de l'Offre, sur 0–100.")


def variables_pre_tri(contexte: Contexte) -> dict[str, str]:
    return {"attentes": _attentes(contexte), "profil": contexte.profil}


def _attentes(contexte: Contexte) -> str:
    """Ce que le LLM doit savoir des Attentes ; les poids et le seuil restent au code."""
    attentes = contexte.attentes.model_dump(
        mode="json", include={"criteres_eliminatoires", "mobilite"}
    )
    return yaml.safe_dump(attentes, allow_unicode=True, sort_keys=False).strip()


CRITERES_DU_LLM = (
    "nature_technique",
    "ambition",
    "stack",
    "seniorite",
    "type_employeur",
    "trajet",
)
"""Les Critères pondérés que juge le LLM ; le contrat et la langue sont notés par le code."""


class CitationFiche(BaseModel):
    fiche: str = Field(description="L'identifiant de la Fiche projet.")
    extrait: str = Field(description="Un extrait recopié mot pour mot de la fiche.")


class EvaluationCritere(BaseModel):
    appreciation: Appreciation
    justification: str
    citations_offre: list[str] = Field(
        default_factory=list, description="Des extraits recopiés mot pour mot de l'Offre."
    )
    citations_fiches: list[CitationFiche] = Field(default_factory=list)


class SortieAdequation(BaseModel):
    champs: ChampsExtraits
    nature_technique: EvaluationCritere
    ambition: EvaluationCritere
    stack: EvaluationCritere
    seniorite: EvaluationCritere
    type_employeur: EvaluationCritere
    trajet: EvaluationCritere
    langue: Langue | None = Field(description="La langue de l'Offre.")
    verdict: Verdict
    condition: str | None = Field(
        default=None, description="La condition d'un Verdict « postuler_sous_condition »."
    )
    synthese: str

    def criteres(self) -> dict[str, EvaluationCritere]:
        return {nom: getattr(self, nom) for nom in CRITERES_DU_LLM}


def variables_complete(contexte: Contexte) -> dict[str, str]:
    fiches = "\n\n".join(
        f"### Fiche `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"
        for fiche in contexte.fiches_projet
    )
    return {"attentes": _attentes(contexte), "profil": contexte.profil, "fiches": fiches}
