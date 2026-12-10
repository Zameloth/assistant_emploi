"""La campagne d'évaluation du matching (#69) : le golden set synthétique du persona passé dans le
vrai pipeline d'Adéquation (Dépôt du persona par MCP), sur cassettes.

Les cassettes sont enregistrées dans le test par un modèle scripté (`campagne_support`) puis
rejouées par le socle de production : aucune cassette n'est versionnée, qu'un changement de prompt
rendrait périmée, et aucun vrai appel n'est fait.
"""

import asyncio
from decimal import Decimal

import pytest
from campagne_support import COUT_COMPLETE, COUT_PRE_TRI, ModelesScriptes
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import load_golden_set
from assistant_emploi.evaluation.campagne import Configuration, bake_off, passer_golden_set
from assistant_emploi.evaluation.metriques import calculer_metriques
from assistant_emploi.llm import Cassettes, Etage, JournalCouts, SocleLLM, traces_du_processus


@pytest.fixture
def golden_set(persona):
    return load_golden_set(persona / "evaluation" / "golden_set")


@pytest.fixture
def reglages(url_depot, tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        llm_mode="cassette",
        llm_cassettes=tmp_path / "cassettes",
        llm_effort_triage="low",
        llm_effort_redaction="low",
        depot_api_url=url_depot,
    )


def _scripte(engine, reglages=None):
    """Un socle dont le modèle scripté remplace les vrais appels (sans cassettes)."""
    return SocleLLM(
        ModelesScriptes(),
        JournalCouts(engine),
        efforts={Etage.TRIAGE: "low", Etage.REDACTION: "low"},
    )


def enregistrer(golden_set, reglages):
    """La première campagne : un modèle scripté enregistre les cassettes."""
    scripte = ModelesScriptes()
    modeles = {
        Etage.TRIAGE: reglages.llm_modele_triage,
        Etage.REDACTION: reglages.llm_modele_redaction,
    }

    def socle_enregistreur(engine, _reglages):
        return SocleLLM(
            Cassettes(reglages.llm_cassettes, modeles, enregistreur=scripte),
            JournalCouts(engine),
            efforts={Etage.TRIAGE: "low", Etage.REDACTION: "low"},
        )

    passe = asyncio.run(
        passer_golden_set(golden_set, reglages=reglages, fabrique_socle=socle_enregistreur)
    )
    return passe, scripte


def test_la_campagne_mesure_le_golden_set_synthetique_sur_cassettes(golden_set, reglages):
    enregistrer(golden_set, reglages)  # remplit les cassettes

    passe = asyncio.run(passer_golden_set(golden_set, reglages=reglages))
    m = calculer_metriques(passe.resultats)

    # 16 Offres : 6 go (01 à 06), 10 no-go. Les chiffres se comptent sur le scénario de
    # `campagne_support` : 03 est éliminée à tort (« 3 à 5 ans » lu comme 4), 04 sort « à
    # condition », 05 « passer » ; 08 (no-go) déclenche une fausse Alerte immédiate.
    assert (m.offres, m.sans_texte_complet, m.go, m.no_go) == (16, 0, 6, 10)
    assert m.taux_fausse_elimination == pytest.approx(1 / 6)
    assert m.rappel_go == pytest.approx(4 / 6)  # 01, 02, 04 (« à condition ») et 06
    assert m.precision_alerte == 0.75  # 01, 02, 06 (go) et 08 (no-go)
    assert m.auc == pytest.approx(21 / 25)
    assert m.seuil_alerte.seuil == pytest.approx(95 / 102.5 * 100)
    assert (m.seuil_alerte.precision, m.seuil_alerte.alertes) == (1.0, 3)
    assert m.matrice[("go", "postuler")] == 3
    assert m.matrice[("go", "postuler_sous_condition")] == 1
    assert m.matrice[("go", "passer")] == 1
    assert m.matrice[("go", "eliminee")] == 1
    assert m.matrice[("no-go", "postuler")] == 1
    assert m.matrice[("no-go", "passer")] == 4
    assert m.matrice[("no-go", "eliminee")] == 5
    assert m.taux_drapeau == 0.1  # 11 (Orme) : « passer » à 87,8, sur 10 Adéquations complètes
    assert m.taux_citations_introuvables == 0.25  # 1 sur 4 citations (04)


def test_la_campagne_d_enregistrement_mesure_le_cout_et_la_latence_par_offre(golden_set, reglages):
    passe, scripte = enregistrer(golden_set, reglages)

    m = calculer_metriques(passe.resultats)

    # 10 Offres vont jusqu'à l'Adéquation complète (2 appels), les 6 éliminées au Pré-tri n'en
    # coûtent qu'un.
    assert scripte.appels == 26
    total = 16 * Decimal(str(COUT_PRE_TRI)) + 10 * Decimal(str(COUT_COMPLETE))
    assert m.cout_moyen == total / 16
    assert m.latence_moyenne_ms is not None


def test_un_rejeu_sur_cassettes_donne_les_memes_metriques_sans_cout(golden_set, reglages):
    enregistree, _ = enregistrer(golden_set, reglages)

    rejouee = asyncio.run(passer_golden_set(golden_set, reglages=reglages))

    assert (
        calculer_metriques(rejouee.resultats).auc == calculer_metriques(enregistree.resultats).auc
    )
    assert [r.verdict for r in rejouee.resultats] == [r.verdict for r in enregistree.resultats]
    assert all(r.cout is None for r in rejouee.resultats)


def test_une_offre_sans_texte_complet_est_comptee_a_part(golden_set, reglages):
    atelier = next(o for o in golden_set if o.id.startswith("06_"))
    resume_seul = atelier.model_copy(
        update={"id": "17_resume_seul", "intitule": "Ingénieur MLOps (résumé seul)", "texte": ""}
    )

    passe = asyncio.run(
        passer_golden_set([atelier, resume_seul], reglages=reglages, fabrique_socle=_scripte)
    )
    m = calculer_metriques(passe.resultats)

    assert (m.offres, m.sans_texte_complet) == (1, 1)
    assert [r.sans_texte_complet for r in passe.resultats] == [False, True]


def test_le_bake_off_repete_chaque_configuration_avec_son_modele_son_effort_et_ses_cassettes(
    golden_set, reglages
):
    vus = []

    def fabrique(engine, reglages_de_la_passe):
        vus.append(reglages_de_la_passe)
        return _scripte(engine)

    configurations = [Configuration("modele/a", "low"), Configuration("modele/b", "high")]

    resultats = asyncio.run(
        bake_off(
            golden_set[:2],
            configurations,
            reglages=reglages,
            repetitions=3,
            fabrique_socle=fabrique,
            prefixe_du_run="essai",
        )
    )

    assert [r.configuration for r in resultats] == configurations
    assert [len(r.passes) for r in resultats] == [3, 3]
    assert [p.nom_du_run for p in resultats[1].passes] == [
        "essai-modele/b-high-r1",
        "essai-modele/b-high-r2",
        "essai-modele/b-high-r3",
    ]
    # Une passe par répétition, configuration après configuration.
    assert [(v.llm_modele_triage, v.llm_effort_triage, v.llm_effort_redaction) for v in vus] == (
        [("modele/a", "low", "low")] * 3 + [("modele/b", "high", "high")] * 3
    )
    # Une cassette ne garde qu'un effort : un dossier par effort sous `LLM_CASSETTES`.
    assert [v.llm_cassettes for v in vus] == (
        [reglages.llm_cassettes / "low"] * 3 + [reglages.llm_cassettes / "high"] * 3
    )
    assert vus[0].llm_modele_redaction == reglages.llm_modele_redaction
    assert resultats[0].dispersion["rappel_go"].ecart_type == 0.0  # un rejeu scripté ne varie pas


def test_chaque_offre_a_sa_trace_marquee_du_run_de_la_version_du_prompt_du_modele_et_de_l_effort(
    golden_set, reglages
):
    exporteur = InMemorySpanExporter()
    lumen = golden_set[0]

    with traces_du_processus(reglages, exporteur=exporteur):
        passe = asyncio.run(
            passer_golden_set(
                [lumen], reglages=reglages, fabrique_socle=_scripte, nom_du_run="essai-low"
            )
        )

    [racine] = [s for s in exporteur.get_finished_spans() if s.name == "evaluation_matching"]
    attributs = racine.attributes
    assert attributs["langfuse.session.id"] == "essai-low"
    assert attributs["langfuse.trace.metadata.id_golden"] == lumen.id
    assert attributs["langfuse.trace.metadata.label"] == "go"
    assert attributs["langfuse.trace.metadata.effort"] == "low"
    assert attributs["langfuse.trace.metadata.modele_triage"] == "scripte/triage"
    assert attributs["langfuse.trace.metadata.version_prompt_pre_tri"] == "v1"
    assert attributs["langfuse.trace.metadata.version_prompt_adequation_complete"] == "v1"
    assert set(attributs["langfuse.trace.tags"]) == {
        "evaluation-matching",
        "effort:low",
        "modele-triage:scripte/triage",
        "prompt:v1",
    }
    # Les appels du pipeline sont dans la même trace : Langfuse les rattache à l'Offre.
    trace_id = format(racine.context.trace_id, "032x")
    assert passe.traces == {lumen.id: trace_id}
    appels = [
        s for s in exporteur.get_finished_spans() if s.context.trace_id == racine.context.trace_id
    ]
    assert len(appels) > 1
    assert passe.marqueurs.modele_triage == "scripte/triage"
    assert (passe.marqueurs.version_prompt_pre_tri, passe.marqueurs.effort) == ("v1", "low")
