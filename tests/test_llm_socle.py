import asyncio
import json
import threading
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel, ValidationError
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant_emploi.config import Settings
from assistant_emploi.horloge import HorlogeReglable
from assistant_emploi.llm import (
    CassetteEffortDifferent,
    CassetteManquante,
    Cassettes,
    Etage,
    JournalCouts,
    OpenRouter,
    Prompt,
    SocleLLM,
    TotalJournalier,
    configurer_traces,
    traces_du_processus,
)
from assistant_emploi.llm.traces import identifiant_de_trace, propager_attributs, span_de_tache

RACINE = Path(__file__).resolve().parents[1]


class PreTri(BaseModel):
    elimine: bool


PROMPT = Prompt(nom="pre_tri", version="v1", template="Attentes du persona : $attentes")


class FauxModeles:
    """Source de modèles factice : un FunctionModel par étage, qui répond « non éliminé ».

    Si l'agent a des outils, le premier tour appelle le premier outil, comme un agent qui lit
    une Fiche projet par MCP avant de conclure.
    """

    def __init__(self, cout: float | None = None):
        self.cout = cout
        self.instructions_recues: list[str | None] = []

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.instructions_recues.append(info.instructions)
            details = {"cost": self.cout} if self.cout is not None else None
            deja_appele = any(
                isinstance(partie, ToolReturnPart)
                for message in messages
                for partie in message.parts
            )
            if info.function_tools and not deja_appele:
                appel = ToolCallPart(info.function_tools[0].name, {"reference": "fiche-1"})
            else:
                appel = ToolCallPart(info.output_tools[0].name, {"elimine": False})
            return ModelResponse(
                parts=[appel], model_name=f"faux/{etage}", provider_details=details
            )

        return FunctionModel(repondre, model_name=f"faux/{etage}")


def test_un_agent_rend_une_sortie_typee_avec_le_prompt_rendu(engine):
    modeles = FauxModeles()
    socle = SocleLLM(modeles=modeles, couts=JournalCouts(engine))

    agent = socle.agent(
        PROMPT, etage=Etage.TRIAGE, output_type=PreTri, variables={"attentes": "CDI"}
    )
    resultat = agent.run_sync("Offre : développeur Python, Paris")

    assert resultat.output == PreTri(elimine=False)
    assert modeles.instructions_recues == ["Attentes du persona : CDI"]


def test_le_cout_de_chaque_appel_est_somme_en_decimal_par_etage_et_par_jour_de_paris(engine):
    horloge = HorlogeReglable(datetime(2026, 12, 1, 10, 0, tzinfo=UTC))
    modeles = FauxModeles(cout=0.1)
    socle = SocleLLM(modeles=modeles, couts=JournalCouts(engine, horloge))
    triage = socle.agent(PROMPT, etage=Etage.TRIAGE, output_type=PreTri, variables={"attentes": ""})
    redaction = socle.agent(
        PROMPT, etage=Etage.REDACTION, output_type=PreTri, variables={"attentes": ""}
    )

    triage.run_sync("Offre 1")
    modeles.cout = 0.2
    triage.run_sync("Offre 2")
    redaction.run_sync("Offre 1")
    horloge.regler(datetime(2026, 12, 1, 23, 30, tzinfo=UTC))  # déjà le 2 à Paris
    triage.run_sync("Offre 3")

    assert JournalCouts(engine).totaux_par_etage_et_jour() == [
        TotalJournalier(date(2026, 12, 1), Etage.REDACTION, Decimal("0.2"), appels=1),
        TotalJournalier(date(2026, 12, 1), Etage.TRIAGE, Decimal("0.3"), appels=2),
        TotalJournalier(date(2026, 12, 2), Etage.TRIAGE, Decimal("0.2"), appels=1),
    ]


PREFIXE_SEUL = {"messages": False}


@pytest.mark.parametrize(
    ("etage", "cache_prefixe", "cache_attendu"),
    [
        (Etage.TRIAGE, None, PREFIXE_SEUL),
        (Etage.REDACTION, None, None),
        (Etage.REDACTION, True, PREFIXE_SEUL),
        (Etage.TRIAGE, False, None),
    ],
)
def test_le_prefixe_d_instructions_est_mis_en_cache_par_defaut_au_triage(
    engine, etage, cache_prefixe, cache_attendu
):
    socle = SocleLLM(FauxModeles(), JournalCouts(engine))

    agent = socle.agent(
        PROMPT,
        etage=etage,
        output_type=PreTri,
        variables={"attentes": "CDI"},
        cache_prefixe=cache_prefixe,
        model_settings={"temperature": 0.0},
    )

    # Lu sur l'agent : les modèles qui ne cachent pas (dont le faux) écartent ce réglage.
    reglages = dict(agent.model_settings or {})  # type: ignore[arg-type]
    assert reglages.get("cache") == cache_attendu
    assert reglages["temperature"] == 0.0


class JournalEspion(JournalCouts):
    """Journal réel qui note le thread de chaque écriture."""

    def __init__(self, engine):
        super().__init__(engine)
        self.threads: list[threading.Thread] = []

    def enregistrer(self, appel, cout, **rattachement):
        self.threads.append(threading.current_thread())
        super().enregistrer(appel, cout, **rattachement)


def test_l_ecriture_du_cout_ne_bloque_pas_la_boucle_d_evenements(engine):
    journal = JournalEspion(engine)

    _pre_tri(SocleLLM(FauxModeles(cout=0.1), journal))

    assert journal.threads and threading.main_thread() not in journal.threads


class FauxModelesEnStreaming:
    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        async def diffuser(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
            yield "Verdict : "
            yield "postuler"

        return FunctionModel(stream_function=diffuser, model_name=f"faux/{etage}")


def test_un_appel_en_streaming_est_journalise(engine):
    socle = SocleLLM(FauxModelesEnStreaming(), JournalCouts(engine))
    agent = socle.agent(PROMPT, etage=Etage.REDACTION, variables={"attentes": ""})

    async def diffuser() -> str:
        async with agent.run_stream("Offre 1") as resultat:
            return await resultat.get_output()

    assert asyncio.run(diffuser()) == "Verdict : postuler"
    [total] = JournalCouts(engine).totaux_par_etage_et_jour()
    assert (total.etage, total.appels) == (Etage.REDACTION, 1)


def test_les_cassettes_refusent_explicitement_le_streaming(engine, tmp_path):
    socle = SocleLLM(Cassettes(tmp_path, NOMS_MODELES), JournalCouts(engine))
    agent = socle.agent(PROMPT, etage=Etage.REDACTION, variables={"attentes": ""})

    async def diffuser() -> None:
        async with agent.run_stream("Offre 1") as resultat:
            await resultat.get_output()

    with pytest.raises(NotImplementedError, match="cassettes ne rejouent pas le streaming"):
        asyncio.run(diffuser())


def test_un_cout_nul_reste_nul_et_un_cout_inconnu_est_compte_a_part(engine):
    modeles = FauxModeles(cout=0.0)
    socle = SocleLLM(modeles=modeles, couts=JournalCouts(engine))

    _pre_tri(socle)
    modeles.cout = None
    _pre_tri(socle)

    [total] = JournalCouts(engine).totaux_par_etage_et_jour()
    assert (total.cout, total.appels, total.appels_sans_cout) == (Decimal("0"), 2, 1)


NOMS_MODELES = {Etage.TRIAGE: "faux/triage", Etage.REDACTION: "faux/redaction"}


def _pre_tri(socle: SocleLLM, offre: str = "Offre : développeur Python, Paris") -> PreTri:
    agent = socle.agent(
        PROMPT, etage=Etage.TRIAGE, output_type=PreTri, variables={"attentes": "CDI"}
    )
    return agent.run_sync(offre).output


def test_une_reponse_enregistree_en_cassette_est_rejouee_sans_le_fournisseur(engine, tmp_path):
    reel = FauxModeles(cout=0.002)
    enregistrement = SocleLLM(
        modeles=Cassettes(tmp_path / "cassettes", NOMS_MODELES, enregistreur=reel),
        couts=JournalCouts(engine),
    )
    rejeu = SocleLLM(
        modeles=Cassettes(tmp_path / "cassettes", NOMS_MODELES), couts=JournalCouts(engine)
    )

    assert _pre_tri(enregistrement) == PreTri(elimine=False)
    assert _pre_tri(rejeu) == PreTri(elimine=False)
    assert len(reel.instructions_recues) == 1


def test_un_run_a_plusieurs_tours_avec_outil_est_rejoue_en_entier(engine, tmp_path):
    def lire_fiche(reference: str) -> str:
        """Lit une Fiche projet du persona."""
        return f"Fiche {reference} : API FastAPI, run_id et timestamp journalisés."

    def lancer(socle: SocleLLM) -> PreTri:
        agent = socle.agent(
            PROMPT,
            etage=Etage.TRIAGE,
            output_type=PreTri,
            variables={"attentes": "CDI"},
            tools=[lire_fiche],
        )
        return agent.run_sync("Offre : développeur Python, Paris").output

    reel = FauxModeles(cout=0.002)
    cassettes = tmp_path / "cassettes"
    journal = JournalCouts(engine)

    assert lancer(SocleLLM(Cassettes(cassettes, NOMS_MODELES, enregistreur=reel), journal)) == (
        PreTri(elimine=False)
    )
    assert lancer(SocleLLM(Cassettes(cassettes, NOMS_MODELES), journal)) == PreTri(elimine=False)
    assert len(reel.instructions_recues) == 2


def test_un_cache_miss_nomme_le_prompt_manquant(engine, tmp_path):
    socle = SocleLLM(
        modeles=Cassettes(tmp_path / "cassettes", NOMS_MODELES), couts=JournalCouts(engine)
    )

    with pytest.raises(CassetteManquante, match="prompt « pre_tri » \\(version v1"):
        _pre_tri(socle)


def test_rejouer_une_cassette_ne_coute_rien(engine, tmp_path):
    journal = JournalCouts(engine, HorlogeReglable(datetime(2026, 12, 1, 10, 0, tzinfo=UTC)))
    cassettes = tmp_path / "cassettes"
    reel = FauxModeles(cout=0.002)
    _pre_tri(SocleLLM(Cassettes(cassettes, NOMS_MODELES, enregistreur=reel), journal))

    _pre_tri(SocleLLM(Cassettes(cassettes, NOMS_MODELES), journal))

    assert journal.totaux_par_etage_et_jour() == [
        TotalJournalier(
            date(2026, 12, 1), Etage.TRIAGE, Decimal("0.002"), appels=2, appels_sans_cout=1
        )
    ]


def test_une_autre_offre_ou_un_autre_modele_ne_rejoue_pas_la_cassette(engine, tmp_path):
    cassettes = tmp_path / "cassettes"
    journal = JournalCouts(engine)
    _pre_tri(SocleLLM(Cassettes(cassettes, NOMS_MODELES, enregistreur=FauxModeles()), journal))
    autre_modele = {**NOMS_MODELES, Etage.TRIAGE: "faux/triage-2"}

    with pytest.raises(CassetteManquante):
        _pre_tri(SocleLLM(Cassettes(cassettes, NOMS_MODELES), journal), "Offre : stage, Lyon")
    with pytest.raises(CassetteManquante):
        _pre_tri(SocleLLM(Cassettes(cassettes, autre_modele), journal))


def test_la_trace_porte_pour_langfuse_la_version_du_prompt_et_le_modele(engine):
    exporteur = InMemorySpanExporter()

    # Lu après la sortie : les spans d'un processus court sont vidés à la fermeture.
    with traces_du_processus(Settings(_env_file=None), exporteur=exporteur):
        _pre_tri(SocleLLM(FauxModeles(), JournalCouts(engine)))

    attendus = {"langfuse.version": "v1"}
    for cle, valeur in {
        "tache": "pre_tri",
        "version_prompt": "v1",
        "etage": "triage",
        "modele": "faux/triage",
    }.items():
        attendus[f"langfuse.observation.metadata.{cle}"] = valeur
        attendus[f"langfuse.trace.metadata.{cle}"] = valeur
    attributs = [dict(span.attributes or {}) for span in exporteur.get_finished_spans()]
    assert any(attendus.items() <= span.items() for span in attributs), attributs


def test_la_generation_porte_pour_langfuse_le_cout_rendu_par_openrouter(engine):
    exporteur = InMemorySpanExporter()

    with traces_du_processus(Settings(_env_file=None), exporteur=exporteur):
        _pre_tri(SocleLLM(FauxModeles(cout=0.00123), JournalCouts(engine)))

    # Langfuse ne connaît pas le prix des modèles servis par OpenRouter : sans coût fourni, il
    # affiche 0. Le coût va sur la génération (le span `chat`), pas sur celui de l'agent, que
    # Langfuse ignore pour le coût.
    [generation] = [
        dict(s.attributes or {})
        for s in exporteur.get_finished_spans()
        if (s.attributes or {}).get("gen_ai.operation.name") == "chat"
    ]
    assert json.loads(generation["langfuse.observation.cost_details"]) == {"total": 0.00123}


def test_sans_cout_rendu_la_generation_ne_declare_aucun_cout(engine):
    exporteur = InMemorySpanExporter()

    with traces_du_processus(Settings(_env_file=None), exporteur=exporteur):
        _pre_tri(SocleLLM(FauxModeles(), JournalCouts(engine)))

    assert not any(
        "langfuse.observation.cost_details" in (s.attributes or {})
        for s in exporteur.get_finished_spans()
    )


def test_hors_du_processus_trace_les_agents_ne_sont_plus_instrumentes(engine):
    exporteur = InMemorySpanExporter()
    with traces_du_processus(Settings(_env_file=None), exporteur=exporteur):
        pass

    _pre_tri(SocleLLM(FauxModeles(), JournalCouts(engine)))

    assert exporteur.get_finished_spans() == ()


class AccuseReception(BaseModel):
    accuse: bool


FIXTURES = RACINE / "tests" / "fixtures" / "llm"


def test_l_agent_de_test_tourne_sur_cassette_sans_cle(engine, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("LLM_MODE", "cassette")
    monkeypatch.setenv("LLM_CASSETTES", str(FIXTURES / "cassettes"))
    monkeypatch.setenv("LLM_MODELE_TRIAGE", "fournisseur/modele-triage")
    socle = SocleLLM.depuis_reglages(Settings(_env_file=None), engine, pseudonymes=None)

    agent = socle.agent(
        Prompt.charger(FIXTURES / "prompts" / "agent_de_test.v1.md"),
        etage=Etage.TRIAGE,
        output_type=AccuseReception,
        variables={"entreprise": "Exemple SA"},
    )
    resultat = agent.run_sync("Nous avons bien reçu votre candidature et revenons vers vous.")

    assert resultat.output == AccuseReception(accuse=True)


@pytest.mark.parametrize("cle", [None, ""])
@pytest.mark.parametrize("mode", ["reel", "enregistrement"])
def test_un_mode_payant_sans_cle_openrouter_echoue_au_demarrage(engine, monkeypatch, mode, cle):
    if cle is None:
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENROUTER_API_KEY", cle)
    monkeypatch.setenv("LLM_MODE", mode)

    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        SocleLLM.depuis_reglages(Settings(_env_file=None), engine, pseudonymes=None)


def test_un_dossier_de_cassettes_vide_vaut_non_renseigne(monkeypatch):
    monkeypatch.setenv("LLM_CASSETTES", "")

    assert Settings(_env_file=None).llm_cassettes is None


def test_le_dossier_des_cassettes_doit_etre_absolu(monkeypatch):
    monkeypatch.setenv("LLM_CASSETTES", "cassettes")

    with pytest.raises(ValidationError, match="LLM_CASSETTES"):
        Settings(_env_file=None)


@pytest.mark.parametrize("mode", ["cassette", "enregistrement"])
def test_un_mode_a_cassettes_sans_dossier_echoue_au_demarrage(engine, monkeypatch, mode):
    monkeypatch.delenv("LLM_CASSETTES", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("LLM_MODE", mode)

    with pytest.raises(ValueError, match="LLM_CASSETTES"):
        SocleLLM.depuis_reglages(Settings(_env_file=None), engine, pseudonymes=None)


def test_en_mode_reel_l_agent_vise_le_modele_openrouter_de_l_etage(engine, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "reel")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("LLM_MODELE_REDACTION", "fournisseur/modele-redaction")
    socle = SocleLLM.depuis_reglages(Settings(_env_file=None), engine, pseudonymes=None)

    agent = socle.agent(PROMPT, etage=Etage.REDACTION, variables={"attentes": ""})

    assert isinstance(agent.model, Model)
    assert agent.model.model_name == "fournisseur/modele-redaction"
    assert agent.model.system == "openrouter"


def test_sans_langfuse_les_traces_ne_sont_pas_exportees(monkeypatch):
    for variable in (
        "LANGFUSE_BASE_URL",
        "LANGFUSE_HOST",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)

    assert configurer_traces(Settings(_env_file=None)) is None


@pytest.mark.parametrize("variable_url", ["LANGFUSE_BASE_URL", "LANGFUSE_HOST"])
def test_avec_langfuse_les_traces_sont_exportees(variable_url, monkeypatch):
    # `LANGFUSE_BASE_URL` est le nom actuel des SDK Langfuse ; `LANGFUSE_HOST` reste accepté.
    for variable in ("LANGFUSE_BASE_URL", "LANGFUSE_HOST"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv(variable_url, "http://langfuse.local:3000")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")

    traces = configurer_traces(Settings(_env_file=None))

    assert isinstance(traces, TracerProvider)
    traces.shutdown()


def _completion(contenu: str) -> dict:
    return {
        "id": "gen-test",
        "object": "chat.completion",
        "created": 0,
        "model": "fournisseur/modele-triage",
        "provider": "Fournisseur",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": contenu},
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
    }


def test_openrouter_route_chaque_etage_vers_ses_fournisseurs_pour_relire_le_cache(engine):
    corps = []

    def repondre(requete: httpx2.Request) -> httpx2.Response:
        corps.append(json.loads(requete.content))
        return httpx2.Response(200, json=_completion("ok"))

    reel = OpenRouter(
        "sk-or-test",
        {Etage.TRIAGE: "fournisseur/modele-triage", Etage.REDACTION: "autre/modele"},
        fournisseurs={Etage.TRIAGE: ["fournisseur", "secours"]},
        repli=False,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(repondre)),
    )

    SocleLLM(reel, JournalCouts(engine)).agent(
        PROMPT, etage=Etage.TRIAGE, variables={"attentes": ""}
    ).run_sync("Offre")

    assert corps[0]["provider"] == {
        "order": ["fournisseur", "secours"],
        "allow_fallbacks": False,
        "data_collection": "deny",
        "zdr": True,
    }


def test_par_defaut_un_modele_claude_est_route_vers_vertex_puis_bedrock_sans_retention(
    engine, monkeypatch
):
    """Anthropic en direct n'est pas ZDR chez OpenRouter : Vertex et Bedrock le sont (ADR 0005)."""
    monkeypatch.setenv("LLM_MODE", "reel")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("LLM_MODELE_TRIAGE", "anthropic/claude-haiku-5.5")
    monkeypatch.setenv("LLM_FOURNISSEURS_REDACTION", '["azure", "anthropic"]')
    socle = SocleLLM.depuis_reglages(Settings(_env_file=None), engine, pseudonymes=None)

    triage = socle.agent(PROMPT, etage=Etage.TRIAGE, variables={"attentes": ""})
    redaction = socle.agent(PROMPT, etage=Etage.REDACTION, variables={"attentes": ""})

    assert triage.model.settings["openrouter_provider"] == {
        "order": ["google-vertex", "amazon-bedrock"],
        "allow_fallbacks": True,
        "data_collection": "deny",
        "zdr": True,
    }
    assert redaction.model.settings["openrouter_provider"]["order"] == ["azure", "anthropic"]
    assert redaction.model.settings["openrouter_provider"]["zdr"] is True


def test_par_defaut_un_autre_modele_est_route_vers_son_fournisseur_d_origine(engine):
    reel = OpenRouter("sk-or-test", {Etage.TRIAGE: "deepseek/deepseek-v4.1-flash"})

    reglages = reel.modele(Etage.TRIAGE, PROMPT).settings["openrouter_provider"]

    assert reglages["order"] == ["deepseek"]
    assert reglages["data_collection"] == "deny" and reglages["zdr"] is True


class _ModelesAvecIdentifiant:
    """Un fournisseur qui renvoie, comme OpenRouter, l'identifiant de sa génération."""

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            appel = ToolCallPart(info.output_tools[0].name, {"elimine": False})
            return ModelResponse(
                parts=[appel], model_name="faux", provider_response_id="gen-12345-secret"
            )

        return FunctionModel(repondre, model_name="faux")


def test_l_identifiant_de_generation_du_fournisseur_n_est_pas_ecrit_dans_la_cassette(
    engine, tmp_path
):
    cassettes = tmp_path / "cassettes"
    socle = SocleLLM(
        Cassettes(cassettes, NOMS_MODELES, enregistreur=_ModelesAvecIdentifiant()),
        JournalCouts(engine),
    )

    _pre_tri(socle)

    [cassette] = (cassettes / "pre_tri").glob("*.json")
    assert "gen-12345-secret" not in cassette.read_text()


def test_chaque_appel_est_rattache_a_son_offre_avec_sa_latence(engine):
    socle = SocleLLM(FauxModeles(cout=0.01), JournalCouts(engine))
    agent = socle.agent(
        PROMPT, etage=Etage.TRIAGE, output_type=PreTri, variables={"attentes": ""}, offre_id=7
    )

    agent.run_sync("Offre : développeur Python, Paris")
    _pre_tri(socle)  # sans Offre

    [appel] = JournalCouts(engine).appels_de_l_offre(7)
    assert (appel.etage, appel.tache, appel.modele, appel.cout) == (
        Etage.TRIAGE,
        "pre_tri",
        "faux/triage",
        Decimal("0.01"),
    )
    assert appel.latence_ms is not None and appel.latence_ms >= 0


def test_le_socle_dit_quel_modele_sert_un_etage(engine):
    socle = SocleLLM(FauxModeles(), JournalCouts(engine))

    assert socle.nom_du_modele(PROMPT, etage=Etage.REDACTION) == "faux/redaction"


def test_un_span_de_tache_va_aux_traces_du_processus_englobant_apres_une_imbrication():
    exterieur, interieur = InMemorySpanExporter(), InMemorySpanExporter()

    with traces_du_processus(Settings(_env_file=None), exporteur=exterieur):
        with traces_du_processus(Settings(_env_file=None), exporteur=interieur):
            pass
        with span_de_tache("tache") as span:
            trace = identifiant_de_trace(span)

    [enregistre] = exterieur.get_finished_spans()
    assert enregistre.name == "tache"
    assert trace == format(enregistre.context.trace_id, "032x")
    with span_de_tache("hors_processus") as span:
        assert identifiant_de_trace(span) is None


def test_les_attributs_propages_vont_sur_le_span_et_sur_tous_ses_descendants():
    """Langfuse v4 lit les attributs de trace et d'expérience sur chaque observation."""
    exporteur = InMemorySpanExporter()

    with (
        traces_du_processus(Settings(_env_file=None), exporteur=exporteur),
        span_de_tache("tache") as span,
    ):
        with (
            propager_attributs(span, {"cle.a": "x", "liste": ["t1", "t2"]}),
            span_de_tache("enfant"),
            span_de_tache("petit_enfant"),
        ):
            pass
        with span_de_tache("apres"):
            pass

    spans = {s.name: s.attributes for s in exporteur.get_finished_spans()}
    for nom in ("tache", "enfant", "petit_enfant"):
        assert spans[nom]["cle.a"] == "x"
        assert tuple(spans[nom]["liste"]) == ("t1", "t2")
    assert "cle.a" not in spans["apres"]


def _socle_openrouter_espion(engine, corps: list[dict], usage: dict | None = None, **socle):
    def repondre(requete: httpx2.Request) -> httpx2.Response:
        corps.append(json.loads(requete.content))
        completion = _completion("ok")
        if usage:
            completion["usage"] = usage
        return httpx2.Response(200, json=completion)

    reel = OpenRouter(
        "sk-or-test",
        {
            Etage.TRIAGE: "anthropic/claude-haiku-5.5",
            Etage.REDACTION: "anthropic/claude-sonnet-5.5",
        },
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(repondre)),
    )
    return SocleLLM(reel, JournalCouts(engine), **socle)


@pytest.mark.parametrize("etage", [Etage.TRIAGE, Etage.REDACTION])
def test_l_effort_de_l_etage_part_dans_la_requete_openrouter(engine, etage):
    corps: list[dict] = []
    socle = _socle_openrouter_espion(
        engine, corps, efforts={Etage.TRIAGE: "low", Etage.REDACTION: "medium"}
    )

    socle.agent(PROMPT, etage=etage, variables={"attentes": ""}).run_sync("Offre")

    attendu = {Etage.TRIAGE: "low", Etage.REDACTION: "medium"}[etage]
    assert corps[0]["reasoning"] == {"effort": attendu, "enabled": True}


def test_le_cache_du_prefixe_arrive_dans_la_requete_sans_toucher_a_l_offre(engine):
    corps: list[dict] = []
    socle = _socle_openrouter_espion(engine, corps)

    socle.agent(
        PROMPT, etage=Etage.REDACTION, variables={"attentes": "CDI"}, cache_prefixe=True
    ).run_sync("Offre : développeur Python")

    systeme, utilisateur = corps[0]["messages"]
    assert systeme["role"] == "system"
    assert systeme["content"][-1] == {
        "type": "text",
        "text": "Attentes du persona : CDI",
        "cache_control": {"type": "ephemeral", "ttl": "5m"},
    }
    assert "cache_control" not in json.dumps(utilisateur)


def _socle_cassettes(engine, dossier, effort, enregistreur=None):
    return SocleLLM(
        modeles=Cassettes(dossier, NOMS_MODELES, enregistreur=enregistreur),
        couts=JournalCouts(engine),
        efforts={Etage.TRIAGE: effort} if effort else None,
    )


def test_une_cassette_a_un_autre_effort_que_demande_est_un_echec_explicite(engine, tmp_path):
    dossier = tmp_path / "cassettes"
    _pre_tri(_socle_cassettes(engine, dossier, "low", enregistreur=FauxModeles()))

    with pytest.raises(CassetteEffortDifferent, match="low.*medium"):
        _pre_tri(_socle_cassettes(engine, dossier, "medium"))

    assert _pre_tri(_socle_cassettes(engine, dossier, "low")) == PreTri(elimine=False)


def test_en_enregistrement_un_autre_effort_reenregistre_la_cassette(engine, tmp_path):
    dossier = tmp_path / "cassettes"
    reel = FauxModeles()
    _pre_tri(_socle_cassettes(engine, dossier, "low", enregistreur=reel))

    _pre_tri(_socle_cassettes(engine, dossier, "medium", enregistreur=reel))

    assert len(reel.instructions_recues) == 2
    assert _pre_tri(_socle_cassettes(engine, dossier, "medium")) == PreTri(elimine=False)
    [fichier] = (dossier / "pre_tri").glob("*.json")
    assert json.loads(fichier.read_text())["appel"]["effort"] == "medium"


def test_une_cassette_sans_effort_enregistre_reste_rejouee_a_n_importe_quel_effort(
    engine, tmp_path
):
    dossier = tmp_path / "cassettes"
    _pre_tri(_socle_cassettes(engine, dossier, "low", enregistreur=FauxModeles()))
    [fichier] = (dossier / "pre_tri").glob("*.json")
    contenu = json.loads(fichier.read_text())
    del contenu["appel"]["effort"]  # une cassette d'avant #104
    fichier.write_text(json.dumps(contenu))

    assert _pre_tri(_socle_cassettes(engine, dossier, "high")) == PreTri(elimine=False)


def test_un_effort_de_tache_l_emporte_et_le_journal_note_l_effort_envoye(engine):
    corps: list[dict] = []
    socle = _socle_openrouter_espion(engine, corps, efforts={Etage.REDACTION: "low"})

    socle.agent(
        PROMPT,
        etage=Etage.REDACTION,
        variables={"attentes": ""},
        model_settings={"thinking": "high"},
        offre_id=3,
    ).run_sync("Offre")

    assert corps[0]["reasoning"] == {"effort": "high", "enabled": True}
    [appel] = JournalCouts(engine).appels_de_l_offre(3)
    assert appel.effort == "high"


def test_un_effort_de_tache_nul_n_ecrase_pas_celui_de_l_etage(engine):
    corps: list[dict] = []
    socle = _socle_openrouter_espion(engine, corps, efforts={Etage.REDACTION: "low"})

    socle.agent(
        PROMPT, etage=Etage.REDACTION, variables={"attentes": ""}, model_settings={"thinking": None}
    ).run_sync("Offre")

    assert corps[0]["reasoning"] == {"effort": "low", "enabled": True}


@pytest.mark.parametrize("effort", [False, True, "minimal", "xhigh"])
def test_un_effort_de_tache_hors_low_medium_high_est_refuse(engine, effort):
    socle = _socle_openrouter_espion(engine, [], efforts={Etage.REDACTION: "low"})

    with pytest.raises(ValueError, match="effort"):
        socle.agent(
            PROMPT,
            etage=Etage.REDACTION,
            variables={"attentes": ""},
            model_settings={"thinking": effort},
        )


def test_le_journal_porte_l_effort_et_les_tokens_de_cache_de_chaque_appel(engine):
    usage = {
        "prompt_tokens": 6500,
        "completion_tokens": 400,
        "total_tokens": 6900,
        "cost": 0.0123,
        "prompt_tokens_details": {"cached_tokens": 6000, "cache_write_tokens": 300},
        "completion_tokens_details": {"reasoning_tokens": 250},
    }
    socle = _socle_openrouter_espion(engine, [], usage, efforts={Etage.REDACTION: "medium"})

    socle.agent(
        PROMPT, etage=Etage.REDACTION, variables={"attentes": ""}, cache_prefixe=True, offre_id=7
    ).run_sync("Offre")

    [appel] = JournalCouts(engine).appels_de_l_offre(7)
    assert appel.effort == "medium"
    assert (appel.tokens_entree, appel.tokens_sortie, appel.tokens_raisonnement) == (6500, 400, 250)
    assert (appel.tokens_cache_lus, appel.tokens_cache_ecrits) == (6000, 300)


def test_la_trace_porte_l_effort_en_metadonnee_filtrable(engine):
    exporteur = InMemorySpanExporter()

    with traces_du_processus(Settings(_env_file=None), exporteur=exporteur):
        _pre_tri(SocleLLM(FauxModeles(), JournalCouts(engine), efforts={Etage.TRIAGE: "medium"}))

    attributs = [dict(span.attributes or {}) for span in exporteur.get_finished_spans()]
    attendus = {
        "langfuse.observation.metadata.effort": "medium",
        "langfuse.trace.metadata.effort": "medium",
    }
    assert any(attendus.items() <= span.items() for span in attributs), attributs


def _agent_de_cassette(socle, offre_id=None):
    return socle.agent(
        PROMPT,
        etage=Etage.TRIAGE,
        output_type=PreTri,
        variables={"attentes": "CDI"},
        offre_id=offre_id,
    )


def _cassette_d_avant_104(engine, dossier):
    _pre_tri(_socle_cassettes(engine, dossier, "low", enregistreur=FauxModeles()))
    [fichier] = (dossier / "pre_tri").glob("*.json")
    contenu = json.loads(fichier.read_text())
    del contenu["appel"]["effort"]
    fichier.write_text(json.dumps(contenu))
    return fichier


def test_le_rejeu_d_une_cassette_sans_effort_journalise_un_effort_inconnu(engine, tmp_path):
    dossier = tmp_path / "cassettes"
    _cassette_d_avant_104(engine, dossier)
    exporteur = InMemorySpanExporter()

    with traces_du_processus(Settings(_env_file=None), exporteur=exporteur):
        _agent_de_cassette(_socle_cassettes(engine, dossier, "high"), offre_id=9).run_sync(
            "Offre : développeur Python, Paris"
        )

    [appel] = JournalCouts(engine).appels_de_l_offre(9)
    assert appel.effort is None
    efforts = {
        dict(span.attributes or {}).get("langfuse.observation.metadata.effort")
        for span in exporteur.get_finished_spans()
    }
    assert "high" not in efforts
    assert "inconnu" in efforts


def test_une_cassette_enregistree_sans_effort_est_refusee_a_un_effort_demande(engine, tmp_path):
    dossier = tmp_path / "cassettes"
    _pre_tri(_socle_cassettes(engine, dossier, None, enregistreur=FauxModeles()))
    [fichier] = (dossier / "pre_tri").glob("*.json")
    assert json.loads(fichier.read_text())["appel"]["effort"] is None

    with pytest.raises(CassetteEffortDifferent, match="enregistrée sans effort"):
        _pre_tri(_socle_cassettes(engine, dossier, "low"))


def test_un_effort_passe_au_run_est_refuse(engine):
    socle = _socle_openrouter_espion(engine, [], efforts={Etage.REDACTION: "low"})
    agent = socle.agent(PROMPT, etage=Etage.REDACTION, variables={"attentes": ""})

    with pytest.raises(ValueError, match="effort"):
        agent.run_sync("Offre", model_settings={"thinking": "high"})


def test_un_effort_invalide_est_refuse_a_la_construction_du_socle(engine):
    with pytest.raises(ValueError, match="effort"):
        SocleLLM(FauxModeles(), JournalCouts(engine), efforts={Etage.TRIAGE: "max"})  # type: ignore[dict-item]
