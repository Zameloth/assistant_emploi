"""Les outils de rédaction de l'agent : la façade MCP du service Dépôt, liée à la Candidature en
cours de génération. L'agent ne choisit ni le dossier où il écrit, ni la langue de l'Offre."""

import datetime as dt
from pathlib import Path

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant_emploi.config import Settings
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature
from assistant_emploi.redaction.outils import CandidatureEnRedaction, toolset_redaction

PERSONA = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "persona"


@pytest.fixture
def service(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


def _candidature(service, entreprise: str) -> str:
    return service.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur ML", entreprise=entreprise, source="LinkedIn"),
            date=dt.date(2026, 12, 4),
        )
    )


def _jouer(url: str, en_cours: CandidatureEnRedaction, appels: list[tuple[str, dict]]):
    """Un agent qui fait `appels` d'un coup, puis s'arrête ; rend les outils vus et les retours."""
    vus: dict[str, dict] = {}
    retours: list[ToolReturnPart | RetryPromptPart] = []

    def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        vus.update({outil.name: outil.parameters_json_schema for outil in info.function_tools})
        revenus = [p for p in messages[-1].parts if isinstance(p, ToolReturnPart | RetryPromptPart)]
        if revenus:
            retours.extend(revenus)
            return ModelResponse(parts=[TextPart("fini")])
        return ModelResponse(parts=[ToolCallPart(nom, args) for nom, args in appels])

    toolset = toolset_redaction(Settings(_env_file=None, depot_api_url=url))
    Agent(FunctionModel(repondre), toolsets=[toolset], deps_type=CandidatureEnRedaction).run_sync(
        "Rédige.", deps=en_cours
    )
    return vus, retours


def test_l_agent_n_ecrit_que_dans_la_candidature_en_cours_et_ne_voit_ni_dossier_ni_langue(
    service, servir_depot
):
    en_cours = _candidature(service, "Pixelia")
    autre = _candidature(service, "Nébuleuse")

    vus, retours = _jouer(
        servir_depot(service),
        CandidatureEnRedaction(dossier=en_cours, langue="fr"),
        [("ecrire_lettre", {"candidature": autre, "macros": {"motivation": "Motivation."}})],
    )

    assert set(vus) == {"ecrire_variante_cv", "ecrire_lettre", "compiler_brouillons"}
    for schema in vus.values():
        assert not {"candidature", "langue"} & set(schema.get("properties", {}))
    assert [r.content for r in retours] == ["lettre_motivation/lettre_pixelia.tex"]
    assert service.brouillons(autre).lettre is None
    assert "Motivation." in service.brouillons(en_cours).lettre.tex


def test_un_contenu_d_une_autre_langue_que_l_offre_est_refuse_a_l_agent(service, servir_depot):
    en_cours = _candidature(service, "Pixelia")
    variante = {"contenu": "fr_content", "jobtitle": "ML Engineer", "cvaccroche": "I evaluate."}

    _, retours = _jouer(
        servir_depot(service),
        CandidatureEnRedaction(dossier=en_cours, langue="en"),
        [("ecrire_variante_cv", variante)],
    )

    assert service.brouillons(en_cours).cv is None
    [refus] = retours
    assert "fr_content n'est pas un fichier de contenu en en" in str(refus.content)
