"""Pipeline d'Adéquation : Pré-tri, récupération du texte complet, Adéquation complète.

Le LLM est remplacé au port `SourceModeles` par un faux qui rend une sortie écrite d'avance pour
chaque prompt ; le Profil, les Fiches projet et les Attentes sont lus par MCP sur la façade du
Dépôt du persona.
"""

import asyncio
import os
import re
import shutil
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlalchemy.orm import Session

from assistant_emploi.adequation.contexte import ContexteMcp, contexte_mcp
from assistant_emploi.adequation.pipeline import PipelineAdequation, derniere_adequation
from assistant_emploi.collecte.ats import ClientEnregistre, Greenhouse, Reponse
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.db import get_session
from assistant_emploi.depot.facade_mcp import creer_facade_mcp
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Poids, load_golden_set
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import Etage, JournalCouts, Prompt, SocleLLM
from assistant_emploi.suivi.cache import mettre_a_jour_cache
from assistant_emploi.travaux import NOM_TRAVAIL_ADEQUATION
from assistant_emploi.worker.app import construire_app

INSTANT = datetime(2026, 12, 3, 9, 0, tzinfo=PARIS)
URL_GREENHOUSE = "https://boards.greenhouse.io/lumenanalytics/jobs/1000002"
API_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/lumenanalytics/jobs/1000002"
TEXTE_LUMEN = (
    "CDI, hybride (2 jours sur site). Vous rejoignez l'équipe qui entraîne et sert nos modèles "
    "de prévision de la demande. Stack : Python, PyTorch, Docker."
)


def greenhouse(texte: str) -> dict[str, Greenhouse]:
    """Le registre ATS d'une Offre Greenhouse du persona, réponse enregistrée."""
    offre = {
        "id": 1000002,
        "title": "ML Engineer junior",
        "company_name": "Lumen Analytics",
        "location": {"name": "Paris 10e"},
        "metadata": None,
        "content": f"&lt;p&gt;{texte}&lt;/p&gt;",
        "absolute_url": URL_GREENHOUSE,
    }
    return {"greenhouse": Greenhouse(ClientEnregistre({API_GREENHOUSE: Reponse(200, offre)}))}


class FauxModeles:
    """Un FunctionModel par étage, qui rend la sortie écrite d'avance pour chaque prompt."""

    def __init__(self, sorties: dict[str, dict[str, Any]], cout: float | None = None):
        self.sorties = sorties
        self.cout = cout
        self.appels: list[str] = []
        self.instructions: dict[str, str | None] = {}
        self.contenus: dict[str, str] = {}

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.appels.append(prompt.nom)
            self.instructions[prompt.nom] = info.instructions
            self.contenus[prompt.nom] = "\n".join(
                str(partie.content)
                for message in messages
                for partie in message.parts
                if isinstance(partie, UserPromptPart)
            )
            sortie = ToolCallPart(info.output_tools[0].name, self.sorties[prompt.nom])
            details = {"cost": self.cout} if self.cout is not None else None
            return ModelResponse(
                parts=[sortie], model_name=f"faux/{etage}", provider_details=details
            )

        return FunctionModel(repondre, model_name=f"faux/{etage}")


PRE_TRI_RETENUE = {
    "contrat": "cdi",
    "teletravail": "hybride",
    "region": "Île-de-France",
    "experience_min_ans": None,
    "estimation": 80,
}


def _critere(appreciation="colle", offre=(), fiches=()):
    return {
        "appreciation": appreciation,
        "justification": f"Le critère {appreciation}.",
        "citations_offre": list(offre),
        "citations_fiches": [{"fiche": fiche, "extrait": extrait} for fiche, extrait in fiches],
    }


ADEQUATION_POSTULER = {
    "champs": {"contrat": "cdi", "teletravail": "hybride", "region": "Île-de-France"},
    "nature_technique": _critere(),
    "ambition": _critere(),
    "stack": _critere(),
    "seniorite": _critere(),
    "type_employeur": _critere(),
    "trajet": _critere("inconnu"),
    "langue": "fr",
    "verdict": "postuler",
    "synthese": "Un vrai poste de ML engineer junior : postuler.",
}


@pytest.fixture
def facade(persona, tmp_path):
    return creer_facade_mcp(depot_factice(persona, tmp_path / "depot"))


@pytest.fixture
def persona_au_seuil(persona, tmp_path):
    """Une copie du persona dont `attentes.yaml` fixe un autre seuil d'Alerte immédiate."""

    def _copie(seuil: int):
        copie = tmp_path / "persona"
        shutil.copytree(persona, copie)
        attentes = copie / "attentes.yaml"
        texte = re.sub(
            r"(?m)^seuil_alerte_immediate: .*$",
            f"seuil_alerte_immediate: {seuil}",
            attentes.read_text(),
        )
        attentes.write_text(texte)
        return creer_facade_mcp(depot_factice(copie, tmp_path / "depot_seuil"))

    return _copie


@pytest.fixture
def evaluer(engine, facade):
    """Évalue une Offre avec un faux LLM ; renvoie l'Adéquation et le faux, pour l'inspecter."""

    def _evaluer(offre_id: int, sorties: dict[str, dict[str, Any]], **options):
        modeles = FauxModeles(sorties, cout=options.pop("cout", None))
        pipeline = PipelineAdequation(
            engine=engine,
            socle=SocleLLM(modeles, JournalCouts(engine, HorlogeReglable(INSTANT))),
            contexte=ContexteMcp(options.pop("facade", facade)),
            registre_ats=options.pop("registre_ats", {}),
            horloge=HorlogeReglable(INSTANT),
            **options,
        )
        return asyncio.run(pipeline.evaluer(offre_id)), modeles

    return _evaluer


def _offre(engine, **champs) -> int:
    champs.setdefault("entreprise", "Lumen Analytics")
    champs.setdefault("ville", "Paris 10e")
    with Session(engine) as session:
        resultat = enregistrer_offre(
            session,
            source="Welcome to the Jungle",
            vue_le=datetime(2026, 12, 2, tzinfo=UTC),
            **champs,
        )
        session.commit()
        return resultat.offre.id


def test_une_offre_eliminee_au_pre_tri_ne_passe_pas_en_adequation_complete(engine, evaluer):
    offre_id = _offre(engine, titre="Stage Data Scientist (6 mois)")
    pre_tri = {**PRE_TRI_RETENUE, "contrat": "stage", "estimation": 10}

    adequation, modeles = evaluer(offre_id, {"pre_tri": pre_tri})

    assert modeles.appels == ["pre_tri"]
    assert adequation.eliminee
    assert [(e.critere, e.motif) for e in adequation.eliminations] == [
        ("contrat", "contrat « stage »")
    ]
    assert adequation.verdict is None
    assert adequation.score is None
    assert not adequation.alerte_immediate
    with Session(engine) as session:
        assert derniere_adequation(session, offre_id) == adequation


def test_une_offre_sans_texte_complet_passe_en_adequation_complete_sur_son_resume(engine, evaluer):
    offre_id = _offre(engine, titre="ML Engineer junior")

    adequation, modeles = evaluer(
        offre_id, {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER}
    )

    assert modeles.appels == ["pre_tri", "adequation_complete"]
    assert "ML Engineer junior" in modeles.contenus["adequation_complete"]
    assert not adequation.eliminee
    assert adequation.texte_complet is False
    assert adequation.verdict == "postuler"
    assert adequation.langue == "fr"
    # Poids du persona : tout colle (contrat CDI et langue FR compris) sauf le trajet, inconnu.
    assert adequation.score == pytest.approx(100 / 102.5 * 100)
    notes = {c.critere: c.note for c in adequation.criteres}
    assert notes["contrat"] == 1.0
    assert notes["langue"] == "colle"
    assert notes["trajet"] == "inconnu"
    assert adequation.drapeau_incoherence is False


def test_le_texte_complet_est_recupere_aupres_de_l_ats_avant_l_adequation_complete(engine, evaluer):
    offre_id = _offre(engine, titre="ML Engineer junior", url=URL_GREENHOUSE)

    adequation, modeles = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER},
        registre_ats=greenhouse(TEXTE_LUMEN),
    )

    assert adequation.texte_complet is True
    assert TEXTE_LUMEN in modeles.contenus["adequation_complete"]
    assert TEXTE_LUMEN not in modeles.contenus["pre_tri"]


def test_les_citations_introuvables_dans_l_offre_ou_les_fiches_projet_sont_comptees(
    engine, evaluer
):
    offre_id = _offre(engine, titre="ML Engineer junior", url=URL_GREENHOUSE)
    stack = _critere(
        offre=["Stack : Python, PyTorch, Docker.", "Stack : Rust et Kubernetes."],
        fiches=[
            ("detection_anomalies_capteurs", "rappel de 0,82 sur les pannes étiquetées"),
            ("detection_anomalies_capteurs", "déployé sur toutes les usines du groupe"),
            ("fiche_inexistante", "Python"),
        ],
    )

    adequation, _ = evaluer(
        offre_id,
        {
            "pre_tri": PRE_TRI_RETENUE,
            "adequation_complete": {**ADEQUATION_POSTULER, "stack": stack},
        },
        registre_ats=greenhouse(TEXTE_LUMEN),
    )

    assert adequation.nb_citations_introuvables == 3
    assert [(c.source, c.extrait) for c in adequation.citations_introuvables] == [
        ("offre", "Stack : Rust et Kubernetes."),
        ("detection_anomalies_capteurs", "déployé sur toutes les usines du groupe"),
        ("fiche_inexistante", "Python"),
    ]


@pytest.mark.parametrize(
    ("verdict", "inconnu", "alerte"),
    [
        ("postuler", "trajet", True),  # score 97,6
        ("postuler", "ambition", False),  # score 87,8 : sous le seuil de 90
        ("postuler_sous_condition", "trajet", False),
    ],
)
def test_l_alerte_immediate_suit_le_verdict_et_le_seuil_de_attentes_yaml(
    engine, evaluer, persona_au_seuil, verdict, inconnu, alerte
):
    offre_id = _offre(engine, titre="ML Engineer junior")
    complete = {
        **ADEQUATION_POSTULER,
        "trajet": _critere(),
        inconnu: _critere("inconnu"),
        "verdict": verdict,
    }

    adequation, _ = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": complete},
        facade=persona_au_seuil(90),
    )

    assert adequation.alerte_immediate is alerte


def test_un_verdict_postuler_contredit_par_un_score_sous_50_leve_le_drapeau(engine, evaluer):
    offre_id = _offre(engine, titre="ML Engineer junior")
    coince = {nom: _critere("coince") for nom in ("nature_technique", "ambition", "stack")}

    adequation, _ = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": {**ADEQUATION_POSTULER, **coince}},
    )

    assert adequation.score < 50
    assert adequation.drapeau_incoherence is True
    assert adequation.alerte_immediate is False
    with Session(engine) as session:
        assert derniere_adequation(session, offre_id).drapeau_incoherence is True


def test_un_critere_eliminatoire_revele_par_le_texte_complet_elimine_l_offre(engine, evaluer):
    offre_id = _offre(engine, titre="Data Scientist")
    pre_tri = {**PRE_TRI_RETENUE, "contrat": None}
    complete = {**ADEQUATION_POSTULER, "champs": {"contrat": "stage"}}

    adequation, modeles = evaluer(offre_id, {"pre_tri": pre_tri, "adequation_complete": complete})

    assert modeles.appels == ["pre_tri", "adequation_complete"]
    assert adequation.eliminee
    assert [e.critere for e in adequation.eliminations] == ["contrat"]
    assert adequation.champs.contrat == "stage"
    assert adequation.champs.teletravail == "hybride"  # repris du Pré-tri
    assert adequation.alerte_immediate is False


def test_le_cout_est_enregistre_par_etage_avec_la_version_du_prompt_et_le_modele(engine, evaluer):
    offre_id = _offre(engine, titre="ML Engineer junior")

    adequation, _ = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER},
        cout=0.0125,
    )

    totaux = JournalCouts(engine).totaux_par_etage_et_jour()
    assert [(t.etage, t.cout, t.appels) for t in totaux] == [
        (Etage.REDACTION, Decimal("0.0125"), 1),
        (Etage.TRIAGE, Decimal("0.0125"), 1),
    ]
    assert (adequation.version_prompt_pre_tri, adequation.modele_pre_tri) == ("v1", "faux/triage")
    assert (adequation.version_prompt, adequation.modele) == ("v1", "faux/redaction")


def test_l_etage_de_l_adequation_complete_se_configure(engine, evaluer):
    offre_id = _offre(engine, titre="ML Engineer junior")

    adequation, _ = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER},
        etage_complete=Etage.TRIAGE,
    )

    assert adequation.modele == "faux/triage"
    assert [t.etage for t in JournalCouts(engine).totaux_par_etage_et_jour()] == [Etage.TRIAGE]


def test_l_historique_chez_l_entreprise_accompagne_l_offre_apres_le_prefixe_de_contexte(
    engine, evaluer, persona, tmp_path
):
    mettre_a_jour_cache(depot_factice(persona, tmp_path / "depot_cache"), engine)
    offre_id = _offre(engine, titre="ML Engineer junior", url=URL_GREENHOUSE)

    _, modeles = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER},
        registre_ats=greenhouse(TEXTE_LUMEN),
    )

    contenu = modeles.contenus["adequation_complete"]
    assert "Data Scientist junior" in contenu
    assert "envoyée le 2026-10-14" in contenu
    instructions = modeles.instructions["adequation_complete"]
    fiche = (persona / "projets" / "detection_anomalies_capteurs.md").read_text()
    assert fiche.strip() in instructions
    assert (persona / "cv" / "fr_content.tex").read_text() in instructions
    assert "seuil_alerte_immediate" not in instructions
    assert TEXTE_LUMEN not in instructions


def test_une_offre_en_anglais_est_evaluee_avec_le_profil_en_anglais(engine, evaluer, persona):
    offre_id = _offre(engine, titre="ML Engineer junior", url=URL_GREENHOUSE)
    texte = (
        "You will join the team that trains and serves our demand forecasting models. "
        "We are looking for a junior engineer with experience in Python and PyTorch."
    )

    _, modeles = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER},
        registre_ats=greenhouse(texte),
    )

    instructions = modeles.instructions["adequation_complete"]
    assert (persona / "cv" / "eng_content.tex").read_text() in instructions
    assert (persona / "cv" / "fr_content.tex").read_text() not in instructions


def test_une_panne_de_l_ats_n_empeche_pas_l_adequation_complete(engine, evaluer):
    offre_id = _offre(engine, titre="ML Engineer junior", url=URL_GREENHOUSE)
    en_panne = Greenhouse(ClientEnregistre({API_GREENHOUSE: Reponse(503)}))

    adequation, modeles = evaluer(
        offre_id,
        {"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER},
        registre_ats={"greenhouse": en_panne},
    )

    assert modeles.appels == ["pre_tri", "adequation_complete"]
    assert adequation.texte_complet is False


def test_une_offre_deja_evaluee_ne_l_est_pas_une_seconde_fois_sauf_demande(engine, facade):
    offre_id = _offre(engine, titre="ML Engineer junior")
    modeles = FauxModeles({"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER})
    pipeline = PipelineAdequation(
        engine=engine,
        socle=SocleLLM(modeles, JournalCouts(engine)),
        contexte=ContexteMcp(facade),
        registre_ats={},
        horloge=HorlogeReglable(INSTANT),
    )

    premiere = asyncio.run(pipeline.evaluer(offre_id))
    seconde = asyncio.run(pipeline.evaluer(offre_id))
    nouvelle = asyncio.run(pipeline.evaluer(offre_id, reevaluer=True))

    assert seconde == premiere
    assert nouvelle.id != premiere.id
    assert modeles.appels == ["pre_tri", "adequation_complete"] * 2


def test_une_candidature_a_la_main_fait_evaluer_son_offre_par_le_worker(
    engine, client_web, facade, persona, tmp_path
):
    connector = InMemoryConnector()
    client = client_web(
        job_queue=App(connector=connector),
        depot=depot_factice(persona, tmp_path / "depot_web"),
        horloge=HorlogeReglable(INSTANT),
    )

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    modeles = FauxModeles({"pre_tri": PRE_TRI_RETENUE, "adequation_complete": ADEQUATION_POSTULER})
    pipeline = PipelineAdequation(
        engine=engine,
        socle=SocleLLM(modeles, JournalCouts(engine)),
        contexte=ContexteMcp(facade),
        registre_ats={},
        horloge=HorlogeReglable(INSTANT),
    )
    worker = construire_app(connector, Mock(), (), pipeline_adequation=lambda: pipeline)

    reponse = client.post(
        "/api/candidatures",
        json={"texte": TEXTE_LUMEN, "entreprise": "Exemple Prévision", "titre": "ML Engineer"},
    )
    offre_id = reponse.json()["offre_id"]
    asyncio.run(worker.run_worker_async(wait=False, install_signal_handlers=False))

    assert reponse.status_code == 201
    assert [(j["task_name"], j["args"]) for j in connector.jobs.values()] == [
        (NOM_TRAVAIL_ADEQUATION, {"offre_id": offre_id})
    ]
    assert [j["status"] for j in connector.jobs.values()] == ["succeeded"]
    with Session(engine) as session:
        adequation = derniere_adequation(session, offre_id)
    assert adequation.verdict == "postuler"
    assert adequation.texte_complet is True


# --- De bout en bout, sur cassettes ----------------------------------------------------------

CASSETTES = Path(__file__).parent / "fixtures" / "llm" / "cassettes"


def _offre_du_golden_set(engine, persona, identifiant: str):
    offre = next(
        o for o in load_golden_set(persona / "evaluation" / "golden_set") if o.id == identifiant
    )
    offre_id = _offre(
        engine,
        entreprise=offre.entreprise,
        titre=offre.intitule,
        ville=offre.lieu,
        url=str(offre.url) if offre.url else None,
    )
    return offre_id, offre


def _pipeline_sur_cassettes(engine, url_depot, registre_ats) -> PipelineAdequation:
    """Le pipeline de production, LLM sur cassettes et Dépôt du persona servi en HTTP.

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
        depot_api_url=url_depot,
    )
    return PipelineAdequation(
        engine=engine,
        socle=SocleLLM.depuis_reglages(reglages, engine),
        contexte=contexte_mcp(reglages),
        registre_ats=registre_ats,
        horloge=HorlogeReglable(INSTANT),
    )


def test_de_bout_en_bout_une_offre_du_persona_passe_les_deux_passes(engine, persona, url_depot):
    offre_id, offre = _offre_du_golden_set(engine, persona, "01_lumen_ml_engineer_junior")
    pipeline = _pipeline_sur_cassettes(engine, url_depot, greenhouse(offre.texte))

    adequation = asyncio.run(pipeline.evaluer(offre_id))

    assert not adequation.eliminee
    assert adequation.texte_complet is True
    assert adequation.version_prompt_pre_tri == adequation.version_prompt == "v1"
    assert (adequation.modele_pre_tri, adequation.modele) == (
        "anthropic/claude-haiku-5.5",
        "anthropic/claude-sonnet-5.5",
    )
    assert adequation.langue == "fr"
    assert {c.critere for c in adequation.criteres} == set(Poids.model_fields)
    # Réponse enregistrée : tout colle sauf l'ambition et le type d'employeur, inconnus.
    assert adequation.verdict == "postuler"
    assert adequation.score == pytest.approx(87.5 / 102.5 * 100)
    assert adequation.drapeau_incoherence is False
    assert adequation.alerte_immediate is True  # au-dessus du seuil de 80 du persona
    assert adequation.nb_citations_introuvables == 0
    totaux = JournalCouts(engine).totaux_par_etage_et_jour()
    assert [(t.etage, t.appels) for t in totaux] == [(Etage.REDACTION, 1), (Etage.TRIAGE, 1)]


def test_de_bout_en_bout_une_offre_de_stage_du_persona_est_eliminee_au_pre_tri(
    engine, persona, url_depot
):
    offre_id, _ = _offre_du_golden_set(engine, persona, "12_lumen_stage_data")
    pipeline = _pipeline_sur_cassettes(engine, url_depot, {})

    adequation = asyncio.run(pipeline.evaluer(offre_id))

    assert adequation.eliminee
    assert [e.critere for e in adequation.eliminations] == ["contrat"]
    assert adequation.verdict is None
    totaux = JournalCouts(engine).totaux_par_etage_et_jour()
    assert [(t.etage, t.appels) for t in totaux] == [(Etage.TRIAGE, 1)]
