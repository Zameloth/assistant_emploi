import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlalchemy import create_engine

from assistant_emploi.llm import (
    CassetteManquante,
    Cassettes,
    Etage,
    JournalCouts,
    Prompt,
    ReglagesLLM,
    SocleLLM,
    TotalJournalier,
    configurer_traces,
)

RACINE = Path(__file__).resolve().parents[1]


class PreTri(BaseModel):
    elimine: bool


PROMPT = Prompt(nom="pre_tri", version="v1", template="Attentes du persona : $attentes")


class FauxModeles:
    """Source de modèles factice : un FunctionModel par étage, qui répond « non éliminé »."""

    def __init__(self, cout: float | None = None):
        self.cout = cout
        self.instructions_recues: list[str | None] = []

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.instructions_recues.append(info.instructions)
            details = {"cost": self.cout} if self.cout is not None else None
            return ModelResponse(
                parts=[ToolCallPart(info.output_tools[0].name, {"elimine": False})],
                model_name=f"faux/{etage}",
                provider_details=details,
            )

        return FunctionModel(repondre, model_name=f"faux/{etage}")


class Horloge:
    def __init__(self, instant: datetime):
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant


@pytest.fixture
def engine(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'socle.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config(str(RACINE / "alembic.ini")), "head")
    return create_engine(url)


def test_un_agent_rend_une_sortie_typee_avec_le_prompt_rendu(engine):
    modeles = FauxModeles()
    socle = SocleLLM(modeles=modeles, couts=JournalCouts(engine))

    agent = socle.agent(
        PROMPT, etage=Etage.TRIAGE, output_type=PreTri, variables={"attentes": "CDI"}
    )
    resultat = agent.run_sync("Offre : développeur Python, Paris")

    assert resultat.output == PreTri(elimine=False)
    assert modeles.instructions_recues == ["Attentes du persona : CDI"]


def test_le_cout_de_chaque_appel_est_somme_par_etage_et_par_jour_de_paris(engine):
    horloge = Horloge(datetime(2026, 12, 1, 10, 0, tzinfo=UTC))
    socle = SocleLLM(modeles=FauxModeles(cout=0.002), couts=JournalCouts(engine, horloge))
    triage = socle.agent(PROMPT, etage=Etage.TRIAGE, output_type=PreTri, variables={"attentes": ""})
    redaction = socle.agent(
        PROMPT, etage=Etage.REDACTION, output_type=PreTri, variables={"attentes": ""}
    )

    triage.run_sync("Offre 1")
    triage.run_sync("Offre 2")
    redaction.run_sync("Offre 1")
    horloge.instant = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)  # déjà le 2 à Paris
    triage.run_sync("Offre 3")

    assert JournalCouts(engine).totaux_par_etage_et_jour() == [
        TotalJournalier(jour=date(2026, 12, 1), etage=Etage.REDACTION, cout=0.002, appels=1),
        TotalJournalier(jour=date(2026, 12, 1), etage=Etage.TRIAGE, cout=0.004, appels=2),
        TotalJournalier(jour=date(2026, 12, 2), etage=Etage.TRIAGE, cout=0.002, appels=1),
    ]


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


def test_un_cache_miss_nomme_le_prompt_manquant(engine, tmp_path):
    socle = SocleLLM(
        modeles=Cassettes(tmp_path / "cassettes", NOMS_MODELES), couts=JournalCouts(engine)
    )

    with pytest.raises(CassetteManquante, match="prompt « pre_tri » \\(version v1"):
        _pre_tri(socle)


def test_rejouer_une_cassette_ne_coute_rien(engine, tmp_path):
    journal = JournalCouts(engine, Horloge(datetime(2026, 12, 1, 10, 0, tzinfo=UTC)))
    cassettes = tmp_path / "cassettes"
    reel = FauxModeles(cout=0.002)
    _pre_tri(SocleLLM(Cassettes(cassettes, NOMS_MODELES, enregistreur=reel), journal))

    _pre_tri(SocleLLM(Cassettes(cassettes, NOMS_MODELES), journal))

    assert journal.totaux_par_etage_et_jour() == [
        TotalJournalier(jour=date(2026, 12, 1), etage=Etage.TRIAGE, cout=0.002, appels=2)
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


def test_la_trace_d_un_agent_porte_la_version_du_prompt_et_le_modele(engine):
    exporteur = InMemorySpanExporter()
    traces = TracerProvider()
    traces.add_span_processor(SimpleSpanProcessor(exporteur))

    _pre_tri(SocleLLM(FauxModeles(), JournalCouts(engine), traces=traces))

    metadonnees = [
        json.loads(str(span.attributes["metadata"]))
        for span in exporteur.get_finished_spans()
        if span.attributes and "metadata" in span.attributes
    ]
    assert metadonnees == [
        {"tache": "pre_tri", "version_prompt": "v1", "etage": "triage", "modele": "faux/triage"}
    ]


class AccuseReception(BaseModel):
    accuse: bool


FIXTURES = RACINE / "tests" / "fixtures" / "llm"


def test_l_agent_de_test_tourne_sur_cassette_sans_cle(engine, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("LLM_MODE", "cassette")
    monkeypatch.setenv("LLM_CASSETTES", str(FIXTURES / "cassettes"))
    monkeypatch.setenv("LLM_MODELE_TRIAGE", "fournisseur/modele-triage")
    socle = SocleLLM.depuis_reglages(ReglagesLLM(_env_file=None), engine)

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
        SocleLLM.depuis_reglages(ReglagesLLM(_env_file=None), engine)


def test_en_mode_reel_l_agent_vise_le_modele_openrouter_de_l_etage(engine, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "reel")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("LLM_MODELE_REDACTION", "fournisseur/modele-redaction")
    socle = SocleLLM.depuis_reglages(ReglagesLLM(_env_file=None), engine)

    agent = socle.agent(PROMPT, etage=Etage.REDACTION, variables={"attentes": ""})

    assert isinstance(agent.model, Model)
    assert agent.model.model_name == "fournisseur/modele-redaction"
    assert agent.model.system == "openrouter"


def test_sans_langfuse_les_traces_ne_sont_pas_exportees(monkeypatch):
    for variable in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(variable, raising=False)

    assert configurer_traces(ReglagesLLM(_env_file=None)) is None


def test_avec_langfuse_les_traces_sont_exportees(monkeypatch):
    monkeypatch.setenv("LANGFUSE_HOST", "http://langfuse.local:3000")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")

    traces = configurer_traces(ReglagesLLM(_env_file=None))

    assert isinstance(traces, TracerProvider)
    traces.shutdown()
