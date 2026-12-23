"""Le Socle LLM pseudonymise ce qui part chez le fournisseur (#120) : instructions, messages,
définitions et retours d'outils n'ont que des jetons, et ce que le modèle rend (arguments
d'outils, sortie) revient avec les vraies valeurs."""

import json

from pydantic import BaseModel
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant_emploi.llm import Etage, JournalCouts, Prompt, SocleLLM
from assistant_emploi.llm.pseudonymes import DonneesPersonnelles, Pseudonymes, en_clair

PERSONA = DonneesPersonnelles(
    prenom="Camille", nom="Martin", email="camille.martin@example.com", telephone="0612345678"
)
REELLES = ("Camille", "Martin", "camille.martin@example.com", "0612345678")

PROMPT = Prompt(nom="redaction_dossier", version="v2", template="Le CLAUDE.md : $claude_md")


class Lettre(BaseModel):
    signature: str


class ModeleEspion:
    """Un fournisseur qui garde tout ce qu'il reçoit : il appelle l'outil une fois, puis
    rend une lettre signée par jetons."""

    def __init__(self):
        self.recu: list[str] = []

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.recu.append(
                json.dumps(
                    {
                        "instructions": info.instructions,
                        "messages": [repr(m) for m in messages],
                        "outils": [
                            (o.description, o.parameters_json_schema)
                            for o in [*info.function_tools, *info.output_tools]
                        ],
                    },
                    ensure_ascii=False,
                    default=str,
                )
            )
            deja = any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts)
            if not deja:
                appel = ToolCallPart("ecrire_lettre", {"signature": "[[PRENOM]] [[NOM]]"})
            else:
                appel = ToolCallPart(
                    info.output_tools[0].name, {"signature": "Bien à vous, [[PRENOM]] [[NOM]]"}
                )
            return ModelResponse(parts=[appel], model_name="espion")

        return FunctionModel(repondre, model_name="espion")


def test_le_fournisseur_ne_voit_que_des_jetons_et_les_outils_et_la_sortie_les_vraies_valeurs(
    engine,
):
    espion = ModeleEspion()
    socle = SocleLLM(espion, JournalCouts(engine), pseudonymes=lambda: Pseudonymes(PERSONA))
    ecrit: list[str] = []
    agent = socle.agent(
        PROMPT,
        etage=Etage.REDACTION,
        output_type=Lettre,
        variables={"claude_md": "Dépôt de Camille Martin. Camille n'a jamais fait de Spark."},
    )

    @agent.tool
    def ecrire_lettre(ctx: RunContext, signature: str) -> str:
        """Écrit la lettre de Camille Martin."""
        ecrit.append(signature)
        return "Lettre écrite pour camille.martin@example.com, tél. 0612345678."

    sortie = agent.run_sync("Offre : écrire à camille.martin@example.com").output

    assert len(espion.recu) == 2
    for requete in espion.recu:
        for valeur in REELLES:
            assert valeur not in requete
    assert "[[PRENOM]] [[NOM]]" in espion.recu[0]
    assert ecrit == ["Camille Martin"]
    assert sortie == Lettre(signature="Bien à vous, Camille Martin")


def test_sans_pseudonymes_le_socle_envoie_le_texte_tel_quel(engine):
    espion = ModeleEspion()
    agent = SocleLLM(espion, JournalCouts(engine)).agent(
        PROMPT, etage=Etage.REDACTION, output_type=Lettre, variables={"claude_md": "Camille"}
    )

    @agent.tool_plain
    def ecrire_lettre(signature: str) -> str:
        return "ok"

    agent.run_sync("Offre")

    assert "Camille" in espion.recu[0]


def test_sans_pseudonymes_le_texte_en_clair_part_sans_ses_marques(engine):
    espion = ModeleEspion()
    agent = SocleLLM(espion, JournalCouts(engine)).agent(
        PROMPT, etage=Etage.REDACTION, output_type=Lettre, variables={"claude_md": ""}
    )

    @agent.tool_plain
    def ecrire_lettre(signature: str) -> str:
        return "ok"

    agent.run_sync(f"Offre : {en_clair('Contact : Julie Martin')}")

    assert "Offre : Contact : Julie Martin" in espion.recu[0]
    for marque in ("\ue000", "\ue001", "\\ue000", "\\ue001"):
        assert marque not in espion.recu[0]


def test_le_recruteur_nomme_par_l_offre_part_en_jeton_et_revient_dans_la_lettre(engine):
    recu: list[str] = []

    class Destinataire:
        def modele(self, etage: Etage, prompt: Prompt) -> Model:
            def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                recu.append(repr(messages))
                deja = any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts)
                if not deja:
                    appel = ToolCallPart("ecrire_lettre", {"signature": "[[RECRUTEUR]]"})
                else:
                    appel = ToolCallPart(info.output_tools[0].name, {"signature": "ok"})
                return ModelResponse(parts=[appel], model_name="espion")

            return FunctionModel(repondre, model_name="espion")

    socle = SocleLLM(Destinataire(), JournalCouts(engine), pseudonymes=lambda: Pseudonymes(PERSONA))
    agent = socle.agent(
        PROMPT, etage=Etage.REDACTION, output_type=Lettre, variables={"claude_md": ""}
    )
    ecrit: list[str] = []

    @agent.tool_plain
    def ecrire_lettre(signature: str) -> str:
        ecrit.append(signature)
        return "ok"

    agent.run_sync(en_clair("Offre de Lumen. Contact : Julie Morel, 06 39 98 12 34."))

    assert ecrit == ["Julie Morel"]
    for requete in recu:
        assert "Julie" not in requete and "Morel" not in requete and "39 98" not in requete
