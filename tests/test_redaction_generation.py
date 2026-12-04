"""Génération du Dossier de candidature (#58) : le seam est `GenerateurDossier.generer`.

Le LLM est remplacé au port `SourceModeles` par un faux qui joue un agent : il écrit les
brouillons par les vrais outils MCP du service Dépôt du persona (servi en HTTP), puis rend sa
sortie typée. Le bout en bout sur cassettes est dans `test_redaction_generation_cassettes.py`.
"""

import asyncio
import os
import shutil
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import uvicorn
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlalchemy import delete
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.db import get_session
from assistant_emploi.depot.api import create_app as create_app_depot
from assistant_emploi.depot.compilation import ConfigCompilation
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import load_golden_set
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import Etage, JournalCouts, Prompt, SocleLLM
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.port import Destinataire
from assistant_emploi.notifications.service import abonner
from assistant_emploi.redaction.dossier import inscrire_je_postule, lire_dossier
from assistant_emploi.redaction.generation import AdequationEnAttente, GenerateurDossier
from assistant_emploi.suivi.candidatures import creer_candidature
from assistant_emploi.travaux import mettre_en_file_generation_dossier
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.depot_mcp import toolset_redaction

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
JE_POSTULE = datetime(2026, 12, 4, 9, 0, tzinfo=PARIS)
PRET = datetime(2026, 12, 4, 9, 7, tzinfo=PARIS)
TEXTE_FR = (
    "CDI à Paris. Vous rejoignez l'équipe qui entraîne et sert nos modèles de vision. "
    "Stack : Python, PyTorch, Docker. Débutant accepté."
)
TEXTE_EN = (
    "Permanent role in Paris. You will join the team that trains and serves our vision models. "
    "Our stack is Python, PyTorch and Docker. Junior profiles are welcome."
)
MOTIVATION = (
    "Dans un projet personnel, j'ai construit un jeu de 60 questions pour évaluer un "
    "assistant de recherche documentaire."
)


@pytest.fixture
def service(tmp_path):
    return depot_factice(
        PERSONA,
        tmp_path / "depot",
        compilation=ConfigCompilation(chemins_tex=(RACINE / "tests" / "tex",)),
    )


@pytest.fixture
def url_service(service):
    """L'API interne et la façade MCP de `service`, servies par uvicorn."""
    serveur = uvicorn.Server(
        uvicorn.Config(create_app_depot(service), host="127.0.0.1", port=0, log_level="warning")
    )
    fil = threading.Thread(target=serveur.run, daemon=True)
    fil.start()
    while not serveur.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{serveur.servers[0].sockets[0].getsockname()[1]}"
    serveur.should_exit = True
    fil.join(timeout=5)


class AgentJoue:
    """Un faux modèle qui joue l'agent de rédaction : il appelle les outils d'écriture avec les
    arguments donnés, puis rend `sortie` une fois les outils revenus."""

    def __init__(self, appels: list[tuple[str, dict[str, Any]]], sortie: dict[str, Any]):
        self.appels = appels
        self.sortie = sortie
        self.instructions: str | None = None
        self.message: str = ""
        self.retours: list[ToolReturnPart] = []

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.instructions = info.instructions
            self.message = "\n".join(
                str(p.content) for m in messages for p in m.parts if isinstance(p, UserPromptPart)
            )
            retours = [p for p in messages[-1].parts if isinstance(p, ToolReturnPart)]
            if not retours:
                return ModelResponse(parts=[ToolCallPart(nom, args) for nom, args in self.appels])
            self.retours = retours
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, self.sortie)])

        return FunctionModel(repondre, model_name=f"faux/{etage}")


def _offre(
    session,
    *,
    entreprise="Pixelia",
    titre="Ingénieur ML junior",
    texte=TEXTE_FR,
    contrat="cdi",
    langue="fr",
) -> int:
    offre = enregistrer_offre(
        session,
        source="LinkedIn",
        entreprise=entreprise,
        titre=titre,
        ville="Paris",
        texte=texte,
        vue_le=datetime(2026, 12, 1, tzinfo=UTC),
    ).offre
    session.add(
        Adequation(
            offre_id=offre.id,
            evaluee_le=datetime(2026, 12, 1, tzinfo=UTC),
            etape="terminee",
            version_prompt_pre_tri="v1",
            modele_pre_tri="faux",
            estimation=80,
            champs={"titre": titre, "contrat": contrat},
            eliminations=[],
            etape_elimination=None,
            version_prompt="v1",
            modele="faux",
            texte_complet=True,
            langue=langue,
            criteres=[],
            verdict="postuler",
            condition=None,
            synthese="Synthèse.",
            score=80.0,
            drapeau_incoherence=False,
            citations_introuvables=[],
            alerte_immediate=False,
        )
    )
    session.flush()
    return offre.id


def _je_postule(engine, service, **offre) -> str:
    with Session(engine) as session:
        offre_id = _offre(session, **offre)
        dossier = creer_candidature(session, service, offre_id, JE_POSTULE.date()).dossier
        inscrire_je_postule(session, dossier, offre_id=offre_id, moment=JE_POSTULE)
        session.commit()
    return dossier


@pytest.fixture
def generateur(engine, service, url_service):
    def _generateur(agent: AgentJoue, push=None) -> GenerateurDossier:
        return GenerateurDossier(
            engine=engine,
            socle=SocleLLM(agent, JournalCouts(engine)),
            depot=service,
            toolset=toolset_redaction(Settings(_env_file=None, depot_api_url=url_service)),
            horloge=HorlogeReglable(PRET),
            push=push,
        )

    return _generateur


def _ecritures(dossier: str, contenu: str = "fr_content", motivation: str = MOTIVATION):
    return [
        (
            "ecrire_variante_cv",
            {
                "candidature": dossier,
                "contenu": contenu,
                "jobtitle": "Ingénieure ML junior",
                "cvaccroche": "Data scientist junior, j'évalue mes modèles avant de les livrer.",
            },
        ),
        (
            "ecrire_lettre",
            {
                "candidature": dossier,
                "macros": {
                    "entreprise": "Pixelia",
                    "poste": "Ingénieur ML junior",
                    "motivation": motivation,
                },
            },
        ),
    ]


SORTIE = {
    "justifications": {},
    "citations": [
        {
            "fiche_id": "assistant_recherche_documentaire",
            "passage": "Jeu d'évaluation de 60 questions",
        }
    ],
    "modifications_de_contenu": [],
}


def test_le_dossier_est_redige_par_les_outils_de_l_agent_verifie_puis_pret_a_relire(
    engine, service, generateur
):
    dossier = _je_postule(engine, service)
    agent = AgentJoue(_ecritures(dossier), SORTIE)

    asyncio.run(generateur(agent).generer(dossier))

    brouillons = service.brouillons(dossier)
    assert brouillons.cv.chemin == "cv/cv_fr_pixelia.tex"
    assert brouillons.lettre.chemin == "lettre_motivation/lettre_pixelia.tex"
    with Session(engine) as session:
        lu = lire_dossier(session, dossier)
    assert lu.statut == "pret_a_relire"
    assert (lu.je_postule_le, lu.pret_a_relire_le) == (JE_POSTULE, PRET)
    assert (lu.variante_cv, lu.lettre) == (brouillons.cv.chemin, brouillons.lettre.chemin)
    assert {c.id for c in lu.rapport.checks} >= {"compilation", "macros_autorisees", "langue"}
    assert lu.citations[0].fiche_id == "assistant_recherche_documentaire"


def test_une_offre_en_anglais_ne_propose_que_le_contenu_anglais_du_cv(engine, service, generateur):
    dossier = _je_postule(engine, service, texte=TEXTE_EN, langue="en", titre="ML Engineer")
    agent = AgentJoue(_ecritures(dossier, contenu="eng_content"), SORTIE)

    lu = asyncio.run(generateur(agent).generer(dossier))

    assert "### `eng_content`" in agent.instructions
    assert "fr_content" not in agent.instructions
    assert "Langue de l'Offre : anglais" in agent.message
    assert "Date d'envoi : 4 December 2026" in agent.message
    assert lu.langue == "en"
    assert lu.variante_cv == "cv/cv_eng_pixelia.tex"


def test_les_exemples_de_style_excluent_la_lettre_de_l_entreprise_de_l_offre(
    engine, service, generateur
):
    dossier = _je_postule(engine, service, entreprise="Lumen Analytics")
    agent = AgentJoue(_ecritures(dossier), SORTIE)

    asyncio.run(generateur(agent).generer(dossier))

    assert "lettre_motivation/lettre_exemple.tex" in agent.instructions
    assert "lettre_lumen_analytics" not in agent.instructions


def test_une_modification_de_contenu_est_stockee_a_part_avec_son_diff_sans_toucher_au_depot(
    engine, service, generateur
):
    dossier = _je_postule(engine, service)
    proposee = {
        "fichier": "fr_content",
        "avant": "\\item Python, SQL",
        "apres": "\\item Python, SQL, PyTorch",
        "justification": "L'Offre met PyTorch en avant.",
    }
    introuvable = {**proposee, "avant": "Un passage absent du fichier"}
    agent = AgentJoue(
        _ecritures(dossier), {**SORTIE, "modifications_de_contenu": [proposee, introuvable]}
    )

    lu = asyncio.run(generateur(agent).generer(dossier))

    applicable, sans_diff = lu.modifications_de_contenu
    assert (applicable.fichier, applicable.statut) == ("cv/fr_content.tex", "proposee")
    assert "-  \\item Python, SQL\n+  \\item Python, SQL, PyTorch\n" in applicable.diff
    assert applicable.justification == "L'Offre met PyTorch en avant."
    assert sans_diff.diff is None
    contenu = next(c for c in service.contenus_cv() if c.nom == "fr_content")
    assert contenu.tex == (PERSONA / "cv" / "fr_content.tex").read_text()


def test_sans_adequation_terminee_la_generation_attend_et_ne_redige_rien(
    engine, service, generateur
):
    dossier = _je_postule(engine, service)
    with Session(engine) as session, session.begin():
        session.execute(delete(Adequation))
    agent = AgentJoue(_ecritures(dossier), SORTIE)

    with pytest.raises(AdequationEnAttente):
        asyncio.run(generateur(agent).generer(dossier))

    assert agent.instructions is None
    with Session(engine) as session:
        assert lire_dossier(session, dossier).statut == "en_attente"


def test_le_dossier_pret_a_relire_est_annonce_par_web_push(engine, service, generateur):
    dossier = _je_postule(engine, service)
    push = PushFactice()
    with Session(engine) as session, session.begin():
        abonner(
            session,
            Destinataire("https://push.example/1", "cle", "auth"),
            libelle="Téléphone",
            maintenant=JE_POSTULE,
        )

    asyncio.run(generateur(AgentJoue(_ecritures(dossier), SORTIE), push).generer(dossier))

    [envoi] = push.envoyees
    assert envoi.notification.titre == "Dossier prêt à relire"
    assert envoi.notification.url == f"/candidatures/{dossier}"
    assert "Pixelia" in envoi.notification.corps


class AdequationDejaFaite:
    async def evaluer(self, offre_id: int) -> None:
        return None


def test_je_postule_lance_la_generation_du_dossier_dans_le_worker(
    engine, service, generateur, client_web
):
    connector = InMemoryConnector()
    client = client_web(
        job_queue=App(connector=connector), depot=service, horloge=HorlogeReglable(JE_POSTULE)
    )

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    with Session(engine) as session, session.begin():
        offre_id = _offre(session)
    agent = AgentJoue(_ecritures("Pixelia_2026-12-04"), SORTIE)
    worker = construire_app(
        connector,
        Mock(),
        (),
        pipeline_adequation=AdequationDejaFaite,
        generateur_dossier=lambda: generateur(agent),
    )

    reponse = client.post("/api/candidatures", json={"offre_id": offre_id})
    asyncio.run(worker.run_worker_async(wait=False, install_signal_handlers=False))

    assert reponse.json()["dossier"] == "Pixelia_2026-12-04"
    assert [j["status"] for j in connector.jobs.values()] == ["succeeded", "succeeded"]
    with Session(engine) as session:
        lu = lire_dossier(session, "Pixelia_2026-12-04")
    assert (lu.statut, lu.je_postule_le, lu.pret_a_relire_le) == ("pret_a_relire", JE_POSTULE, PRET)


def test_une_generation_qui_attend_l_adequation_est_remise_en_file(engine):
    connector = InMemoryConnector()
    file = App(connector=connector)

    class GenerateurEnAttente:
        async def generer(self, dossier: str):
            raise AdequationEnAttente(dossier)

    worker = construire_app(connector, Mock(), (), generateur_dossier=GenerateurEnAttente)

    async def scenario():
        async with file.open_async():
            await mettre_en_file_generation_dossier(file, "Pixelia_2026-12-04")
        await worker.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())

    [travail] = connector.jobs.values()
    assert (travail["status"], travail["attempts"]) == ("todo", 1)


# --- De bout en bout, sur cassettes et sur le persona ----------------------------------------

CASSETTES = RACINE / "tests" / "fixtures" / "llm" / "cassettes"
TEMPLATES = ("lettre_motivation/template.tex", "lettre_motivation/profil.tex", "cv/cv_main.tex")
"""Les templates du persona (il n'a pas de `template_v2.tex`) : jamais modifiés."""
OFFRE_EN = (
    "Pixelia builds computer vision models for retail shelves. As a Junior Machine Learning "
    "Engineer in our Paris team (permanent contract, hybrid), you will train and evaluate "
    "image models in PyTorch, build evaluation sets with the product team, and ship models "
    "as tested Python services with FastAPI and Docker. Junior profiles with an internship "
    "in machine learning are welcome. The team works in English."
)

avec_tex = pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX Live absent")


def _generateur_sur_cassettes(engine, service, url_service) -> GenerateurDossier:
    """Le générateur de production, LLM sur cassettes et Dépôt du persona servi en HTTP.

    `ENREGISTRER_CASSETTES=1` (avec `OPENROUTER_API_KEY`) enregistre les cassettes manquantes
    par de vrais appels OpenRouter ; sans, une cassette manquante fait échouer le test.
    """
    mode = "enregistrement" if os.environ.get("ENREGISTRER_CASSETTES") == "1" else "cassette"
    reglages = Settings(
        _env_file=None,
        llm_mode=mode,
        llm_cassettes=CASSETTES,
        llm_modele_triage="anthropic/claude-haiku-5.5",
        llm_modele_redaction="anthropic/claude-sonnet-5.5",
        depot_api_url=url_service,
    )
    return GenerateurDossier(
        engine=engine,
        socle=SocleLLM.depuis_reglages(reglages, engine),
        depot=service,
        toolset=toolset_redaction(reglages),
        horloge=HorlogeReglable(PRET),
    )


def _templates(racine: Path) -> dict[str, bytes]:
    return {chemin: (racine / chemin).read_bytes() for chemin in TEMPLATES}


@pytest.mark.tex
@avec_tex
def test_de_bout_en_bout_deux_pdf_compiles_passent_les_verifications_sans_toucher_aux_templates(
    engine, service, url_service, tmp_path
):
    offre = next(
        o
        for o in load_golden_set(PERSONA / "evaluation" / "golden_set")
        if o.id == "01_lumen_ml_engineer_junior"
    )
    dossier = _je_postule(
        engine, service, entreprise=offre.entreprise, titre=offre.intitule, texte=offre.texte
    )

    lu = asyncio.run(_generateur_sur_cassettes(engine, service, url_service).generer(dossier))

    clone = tmp_path / "depot" / "clone"
    brouillons = service.brouillons(dossier)
    assert lu.statut == "pret_a_relire"
    assert lu.rapport.reussi, lu.rapport.model_dump_json(indent=2)
    for brouillon in (brouillons.cv, brouillons.lettre):
        assert (clone / brouillon.pdf).read_bytes().startswith(b"%PDF")
    assert brouillons.lettre.chemin == "lettre_motivation/lettre_lumen_analytics_2.tex"
    assert _templates(clone) == _templates(PERSONA)
    suivis = service.modifications_depuis(None).chemins
    assert not {brouillons.cv.chemin, brouillons.lettre.chemin} & set(suivis)
    assert lu.version_prompt == "v1"
    assert lu.modele == "anthropic/claude-sonnet-5.5"


@pytest.mark.tex
@avec_tex
def test_de_bout_en_bout_une_offre_en_anglais_utilise_le_contenu_anglais(
    engine, service, url_service
):
    dossier = _je_postule(
        engine, service, titre="Junior Machine Learning Engineer", texte=OFFRE_EN, langue="en"
    )

    lu = asyncio.run(_generateur_sur_cassettes(engine, service, url_service).generer(dossier))

    cv = service.brouillons(dossier).cv
    assert cv.chemin == "cv/cv_eng_pixelia.tex"
    assert "\\def\\contentfile{eng_content}" in cv.tex
    assert lu.langue == "en"
    assert lu.rapport.reussi, lu.rapport.model_dump_json(indent=2)
