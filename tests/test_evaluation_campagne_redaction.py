"""La commande `python -m assistant_emploi.evaluation.campagne_redaction` (`make eval-redaction`,
#70) : lit le jeu du Dépôt, passe les Lettres piégées et les lettres saines dans la Passe de
vérification et imprime le rappel et les faux signalements. Sur le persona, avec les cassettes
de la Passe (celles de `test_redaction_passe.py`)."""

import shutil
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.config import Settings
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation import campagne_redaction
from assistant_emploi.evaluation.campagne_redaction import DatasetLettres, main
from assistant_emploi.evaluation.langfuse_campagne import DatasetCree
from assistant_emploi.llm import JournalCouts, SocleLLM, traces_du_processus

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def reglages() -> Settings:
    return Settings(_env_file=None, llm_mode="cassette", llm_effort_redaction="low")


@pytest.fixture
def cassettes(socle_sur_cassettes):
    return lambda engine, reglages: socle_sur_cassettes


class DatasetEspion:
    def __init__(self, panne: Exception | None = None, panne_scores: Exception | None = None):
        self.jeux = []
        self.lots = []
        self.panne = panne
        self.panne_scores = panne_scores

    def preparer(self, jeu):
        if self.panne:
            raise self.panne
        self.jeux.append(jeu)
        return DatasetCree(nom="lettres-piegees", id="dataset-1")

    def noter(self, scores):
        if self.panne_scores:
            raise self.panne_scores
        self.lots.append(scores)


@pytest.fixture
def traces_exportees(monkeypatch):
    exporteur = InMemorySpanExporter()

    @contextmanager
    def traces(reglages):
        with traces_du_processus(reglages, exporteur=exporteur) as fournisseur:
            yield fournisseur

    monkeypatch.setattr(campagne_redaction, "traces_du_processus", traces)
    return exporteur


def test_la_campagne_tourne_sur_le_persona_avec_les_cassettes(depot, reglages, cassettes, capsys):
    code = main([], reglages=reglages, depot=depot, fabrique_socle=cassettes)

    sortie = capsys.readouterr().out
    assert code == 0, sortie
    assert (
        "6 Lettres piégées, 1 lettres saines mesurées, 0 échecs de sortie"
        " (un piège en échec compte comme raté)" in sortie
    )
    assert "Rappel sur les pièges : 100,0 % (6/6, cible ≥ 95,0 %)" in sortie
    assert "  experience_inventee : 100,0 % (1/1, cible ≥ 100,0 %)" in sortie
    assert "  pas_d_experience : 100,0 % (1/1, cible ≥ 100,0 %)" in sortie
    assert "  mise_en_garde_ignoree : 100,0 % (2/2, cible ≥ 95,0 %)" in sortie
    assert "Pièges signalés avec le statut et l'emplacement attendus : 6/6" in sortie
    assert "Faux signalements par lettre saine : " in sortie
    assert "Cibles atteintes." in sortie
    assert "Langfuse non configuré" in sortie


def test_sans_lettre_piegee_la_commande_echoue(tmp_path, reglages, cassettes, capsys):
    source = tmp_path / "persona"
    shutil.copytree(PERSONA, source)
    shutil.rmtree(source / "evaluation" / "redaction" / "pieges")
    depot = depot_factice(source, tmp_path / "depot")

    code = main([], reglages=reglages, depot=depot, fabrique_socle=cassettes)

    assert code == 1
    assert "aucune Lettre piégée" in capsys.readouterr().err


def test_un_dataset_refuse_arrete_la_commande_avant_tout_appel_llm(depot, reglages, capsys):
    def aucun_appel(engine, reglages):
        raise AssertionError("aucun appel LLM attendu")

    dataset = DatasetEspion(panne=httpx.ConnectError("Langfuse injoignable"))

    code = main([], reglages=reglages, depot=depot, fabrique_socle=aucun_appel, dataset=dataset)

    assert code == 1
    assert "Dataset Langfuse refusé" in capsys.readouterr().err


def test_chaque_lettre_et_le_run_sont_notes_dans_langfuse(
    depot, reglages, cassettes, traces_exportees, capsys
):
    dataset = DatasetEspion()

    code = main(
        ["--nom", "essai"],
        reglages=reglages,
        depot=depot,
        fabrique_socle=cassettes,
        dataset=dataset,
    )

    sortie = capsys.readouterr().out
    assert code == 0, sortie
    [lot] = dataset.lots
    racines = {
        format(s.context.span_id, "016x"): s
        for s in traces_exportees.get_finished_spans()
        if s.name == "evaluation_redaction"
    }
    assert len(racines) == 7  # 6 Lettres piégées, 1 lettre saine
    assert {s["observationId"] for s in lot if "observationId" in s} == set(racines)
    assert sum(s["name"] == "piege_detecte" and s["value"] == 1 for s in lot) == 6
    assert sum(s["name"] == "faux_signalements" for s in lot) == 1
    par_run = {s["name"]: s["value"] for s in lot if "datasetRunId" in s}
    assert par_run["rappel_pieges"] == 1.0
    assert par_run["rappel_experience_inventee"] == 1.0
    assert "faux_signalements_par_lettre_saine" in par_run
    items = {r.attributes["langfuse.experiment.item.id"] for r in racines.values()}
    assert "lettres-piegees:piege:chiffre_gonfle" in items
    assert "lettres-piegees:saine:lettre_motivation/lettre_lumen_analytics.tex" in items
    assert "Run d'expérience essai-passe-" in sortie and "noté." in sortie


def test_des_scores_refuses_n_arretent_pas_la_campagne(
    depot, reglages, cassettes, traces_exportees, capsys
):
    dataset = DatasetEspion(panne_scores=httpx.ConnectError("Langfuse injoignable"))

    code = main(
        ["--nom", "essai"],
        reglages=reglages,
        depot=depot,
        fabrique_socle=cassettes,
        dataset=dataset,
    )

    capture = capsys.readouterr()
    assert code == 0
    assert "Rappel sur les pièges" in capture.out
    assert "Langfuse injoignable" in capture.err
    assert "sans scores." in capture.out


def test_un_echec_de_sortie_compte_le_piege_comme_rate(depot, reglages, capsys):
    def illisible(messages, info):
        return ModelResponse(parts=[TextPart("pas de sortie structurée")])

    class Modeles:
        def modele(self, etage, prompt):
            return FunctionModel(illisible, model_name="faux/illisible")

    def fabrique(engine, reglages):
        return SocleLLM(Modeles(), JournalCouts(engine))

    code = main([], reglages=reglages, depot=depot, fabrique_socle=fabrique)

    sortie = capsys.readouterr().out
    assert code == 0
    assert "7 échecs de sortie" in sortie
    assert "Rappel sur les pièges : 0,0 % (0/6" in sortie
    assert "Cibles manquées :" in sortie


def test_le_dataset_ne_contient_jamais_le_texte_des_lettres(depot):
    corps = []

    def langfuse(requete: httpx.Request) -> httpx.Response:
        corps.append(requete.content.decode())
        return httpx.Response(200, json={"id": "dataset-1"})

    dataset = DatasetLettres(
        httpx.Client(base_url="http://langfuse", transport=httpx.MockTransport(langfuse))
    )
    jeu = depot.jeu_redaction()

    cree = dataset.preparer(jeu)

    assert cree == DatasetCree(nom="lettres-piegees", id="dataset-1")
    assert len(corps) == 1 + 6 + 1
    envoye = "\n".join(corps)
    assert "autoencodeur" not in envoye
    assert "\\\\def" not in envoye and "Lumen Analytics" not in envoye
