"""Le helper du worker branche la façade MCP du service Dépôt sur un agent PydanticAI."""

from pathlib import Path

from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant_emploi.config import Settings
from assistant_emploi.llm import Cassettes, Etage, JournalCouts, Prompt, SocleLLM
from assistant_emploi.redaction.outils import toolset_redaction
from assistant_emploi.worker.depot_mcp import toolset_depot

RACINE = Path(__file__).resolve().parents[1]
FIXTURES = RACINE / "tests" / "fixtures" / "llm"


def test_un_agent_sur_cassette_lit_une_fiche_projet_du_persona_a_travers_mcp(
    engine, persona, url_depot
):
    socle = SocleLLM(
        Cassettes(FIXTURES / "cassettes", {Etage.TRIAGE: "fournisseur/modele-triage"}),
        JournalCouts(engine),
    )
    reglages = Settings(_env_file=None, depot_api_url=url_depot)
    agent = socle.agent(
        Prompt.charger(FIXTURES / "prompts" / "lecteur_de_fiche.v1.md"),
        etage=Etage.TRIAGE,
        toolsets=[toolset_depot(reglages)],
    )

    resultat = agent.run_sync("Lis la fiche detection_anomalies_capteurs.")

    retours = [
        partie
        for message in resultat.all_messages()
        for partie in message.parts
        if isinstance(partie, ToolReturnPart)
    ]
    fiche = (persona / "projets" / "detection_anomalies_capteurs.md").read_text()
    assert [r.tool_name for r in retours] == ["lire_fiche_projet"]
    assert fiche in str(retours[0].content)
    assert "Détection d'anomalies sur des capteurs industriels" in resultat.output


def test_le_toolset_de_redaction_n_offre_que_l_ecriture_et_la_compilation_des_brouillons(
    url_depot,
):
    reglages = Settings(_env_file=None, depot_api_url=url_depot)

    def noms(toolset) -> set[str]:
        vus: set[str] = set()

        def repondre(messages, info: AgentInfo) -> ModelResponse:
            vus.update(outil.name for outil in info.function_tools)
            return ModelResponse(parts=[TextPart("fini")])

        Agent(FunctionModel(repondre), toolsets=[toolset]).run_sync("Quels outils ?")
        return vus

    lecture = noms(toolset_depot(reglages))
    redaction = noms(toolset_redaction(reglages))

    assert redaction == {"ecrire_variante_cv", "ecrire_lettre", "compiler_brouillons"}
    assert lecture and not lecture & redaction
