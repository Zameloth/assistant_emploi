"""La commande `python -m assistant_emploi.evaluation.campagne_matching` (`make eval`, #69) : lit
le golden set du Dépôt, passe les Offres dans le pipeline et imprime le rapport. Ici sur le
persona synthétique, avec le modèle scripté de `campagne_support` à la place du LLM."""

from contextlib import contextmanager

import httpx
import pytest
from campagne_support import ModelesScriptes
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from assistant_emploi.config import Settings
from assistant_emploi.evaluation import campagne_matching
from assistant_emploi.evaluation.campagne_matching import main, prefixe_par_defaut
from assistant_emploi.evaluation.langfuse_campagne import DatasetCree
from assistant_emploi.llm import Etage, JournalCouts, SocleLLM, traces_du_processus


@pytest.fixture
def reglages(url_depot) -> Settings:
    return Settings(_env_file=None, llm_mode="cassette", depot_api_url=url_depot)


def scripte(engine, reglages):
    return SocleLLM(
        ModelesScriptes(),
        JournalCouts(engine),
        efforts={
            Etage.TRIAGE: reglages.llm_effort_triage,
            Etage.REDACTION: reglages.llm_effort_redaction,
        },
    )


class DatasetEspion:
    def __init__(self, panne: Exception | None = None, panne_scores: Exception | None = None):
        self.appels = []
        self.panne = panne
        self.panne_scores = panne_scores
        self.lots = []

    def preparer(self, offres):
        if self.panne:
            raise self.panne
        self.appels.append(len(offres))
        return DatasetCree(nom="golden-set", id="dataset-1")

    def noter(self, scores):
        if self.panne_scores:
            raise self.panne_scores
        self.lots.append(scores)


@pytest.fixture
def traces_exportees(monkeypatch):
    """Les traces de la commande partent dans un exporteur en mémoire, comme vers Langfuse."""
    exporteur = InMemorySpanExporter()

    @contextmanager
    def traces(reglages):
        with traces_du_processus(reglages, exporteur=exporteur) as fournisseur:
            yield fournisseur

    monkeypatch.setattr(campagne_matching, "traces_du_processus", traces)
    return exporteur


def test_la_commande_imprime_les_metriques_et_le_seuil_a_reporter_a_la_main(reglages, capsys):
    code = main([], reglages=reglages, fabrique_socle=scripte)

    sortie = capsys.readouterr().out
    assert code == 0
    assert "16 Offres mesurées, 0 sans texte, 0 échecs de sortie (comptés à part)" in sortie
    assert "Dont 0 Offres à texte partiel" in sortie
    assert "Pré-tri : prompt v2, modèle anthropic/claude-haiku-5.5, effort low" in sortie
    assert (
        "Adéquation complète : prompt v5, modèle anthropic/claude-sonnet-5.5, effort low" in sortie
    )
    assert "Seuil d'Alerte immédiate actuel (attentes.yaml) : 80,0" in sortie
    assert "Fausse élimination du Pré-tri : 16,7 %" in sortie
    assert "No-go éliminées au Pré-tri : 50,0 %" in sortie
    assert "No-go à motif éliminatoire éliminées au Pré-tri : 100,0 %" in sortie
    assert "Coût du Pré-tri par Offre (toutes) : 0,00100 $" in sortie
    assert "Rappel sur go : 66,7 %" in sortie
    assert "Précision de l'Alerte immédiate : 75,0 %" in sortie
    assert "AUC du score : 0,84" in sortie
    assert "Drapeau d'incohérence : 10,0 %" in sortie
    assert "Citations introuvables : 25,0 %" in sortie
    assert "Coût par Offre : 0,00725 $" in sortie
    assert (
        "Seuil de l'Alerte immédiate : 92,7 (précision 100,0 %, 3 alertes)"
        " : à reporter à la main dans attentes.yaml (seuil_alerte_immediate)"
    ) in sortie
    assert "Matrice Label × Verdict (postuler / à condition / passer / éliminée)" in sortie
    assert "\n  go : 3 / 1 / 1 / 1\n" in sortie
    assert "\n  no-go : 1 / 0 / 4 / 5\n" in sortie
    assert "Langfuse non configuré" in sortie


def test_le_bake_off_repete_les_configurations_et_rapporte_la_variance(reglages, capsys):
    code = main(
        [
            "--bake-off",
            "--modeles-pre-tri",
            "modele/a",
            "--modeles-adequation",
            "modele/c,modele/d",
            "--efforts",
            "low,high",
            "--repetitions",
            "2",
        ],
        reglages=reglages,
        fabrique_socle=scripte,
    )

    sortie = capsys.readouterr().out
    assert code == 0
    # 1 modèle de Pré-tri x 2 modèles d'Adéquation x 2 efforts = 4 configurations.
    assert sortie.count(" : 2 répétitions") == 4
    # `--efforts` vaut pour les deux passes.
    assert (
        "Configuration Pré-tri modele/a (effort low), Adéquation complète modele/c (effort low) :"
        in sortie
    )
    assert (
        "Configuration Pré-tri modele/a (effort high), Adéquation complète modele/d (effort high) :"
        in sortie
    )
    assert "Rappel sur go : 66,7 % ± 0,0 (de 66,7 % à 66,7 %)" in sortie
    assert "No-go éliminées au Pré-tri : 50,0 % ± 0,0 (de 50,0 % à 50,0 %)" in sortie
    assert (
        "No-go à motif éliminatoire éliminées au Pré-tri : 100,0 % ± 0,0 (de 100,0 % à 100,0 %)"
        in sortie
    )
    assert (
        "Coût du Pré-tri par Offre (toutes) : 0,00100 $ ± 0,00000 (de 0,00100 $ à 0,00100 $)"
        in sortie
    )
    assert "Seuil de l'Alerte immédiate : 92,7 ± 0,0" in sortie


def test_le_bake_off_croise_les_efforts_de_chaque_passe(reglages, capsys):
    code = main(
        [
            "--bake-off",
            "--modeles-pre-tri",
            "modele/a",
            "--modeles-adequation",
            "modele/c",
            "--efforts-pre-tri",
            "low,medium",
            "--efforts-adequation",
            "high",
            "--repetitions",
            "1",
        ],
        reglages=reglages,
        fabrique_socle=scripte,
    )

    sortie = capsys.readouterr().out
    assert code == 0
    assert sortie.count(" : 1 répétitions") == 2  # 2 efforts de Pré-tri x 1 effort d'Adéquation
    assert (
        "Configuration Pré-tri modele/a (effort low), Adéquation complète modele/c (effort high) :"
        in sortie
    )
    assert (
        "Configuration Pré-tri modele/a (effort medium), Adéquation complète modele/c"
        " (effort high) :" in sortie
    )


def test_l_option_d_une_passe_l_emporte_sur_efforts_pour_cette_passe_seulement(reglages, capsys):
    code = main(
        [
            "--bake-off",
            "--efforts",
            "low,medium",
            "--efforts-adequation",
            "high",
            "--repetitions",
            "1",
        ],
        reglages=reglages,
        fabrique_socle=scripte,
    )

    sortie = capsys.readouterr().out
    assert code == 0
    assert sortie.count(" : 1 répétitions") == 2
    assert "(effort low), Adéquation complète anthropic/claude-sonnet-5.5 (effort high)" in sortie
    assert (
        "(effort medium), Adéquation complète anthropic/claude-sonnet-5.5 (effort high)" in sortie
    )


def test_le_bake_off_annonce_ses_configurations_et_le_nombre_de_passes_avant_de_les_lancer(
    reglages, capsys
):
    main(
        ["--bake-off", "--modeles-pre-tri", "modele/a,modele/b", "--modeles-adequation", "modele/c"]
        + ["--efforts-pre-tri", "low", "--efforts-adequation", "high", "--repetitions", "2"],
        reglages=reglages,
        fabrique_socle=scripte,
    )

    sortie = capsys.readouterr().out
    assert "Bake-off : 2 configurations x 2 répétitions = 4 passes" in sortie
    assert sortie.index("Bake-off : 2 configurations") < sortie.index("Configuration Pré-tri")
    assert "  Pré-tri modele/a (effort low), Adéquation complète modele/c (effort high)" in sortie
    assert "  Pré-tri modele/b (effort low), Adéquation complète modele/c (effort high)" in sortie


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--bake-off", "--efforts-pre-tri", "low,medium"], "--efforts-adequation"),
        (["--bake-off", "--efforts-adequation", "high"], "--efforts-pre-tri"),
        (["--bake-off", "--efforts", "low,medium", "--efforts-pre-tri", ""], "liste vide"),
        (["--bake-off", "--efforts", ""], "liste vide"),
        (["--bake-off", "--efforts", "low,low"], "en double"),
        (["--bake-off", "--efforts-pre-tri", "low,low", "--efforts", "low"], "en double"),
        (["--efforts-adequation", "high"], "--bake-off"),
        (["--efforts", "low"], "--bake-off"),
        (["--modeles-pre-tri", "modele/a"], "--bake-off"),
        (["--modeles-adequation", "modele/c"], "--bake-off"),
    ],
)
def test_une_ligne_de_commande_de_bake_off_ambigue_est_refusee_avant_tout_appel(
    reglages, arguments, message, capsys
):
    with pytest.raises(SystemExit):
        main(arguments, reglages=reglages, fabrique_socle=scripte)

    assert message in capsys.readouterr().err


def test_une_option_d_une_passe_avec_efforts_explicite_complete_l_autre_passe(reglages, capsys):
    code = main(
        [
            "--bake-off",
            "--efforts",
            "medium",
            "--efforts-pre-tri",
            "low,high",
            "--repetitions",
            "1",
        ],
        reglages=reglages,
        fabrique_socle=scripte,
    )

    assert code == 0
    assert "Bake-off : 2 configurations x 1 répétitions = 2 passes" in capsys.readouterr().out


@pytest.mark.parametrize("option", ["--efforts", "--efforts-pre-tri", "--efforts-adequation"])
def test_un_effort_inconnu_est_refuse_avant_tout_appel(reglages, option, capsys):
    with pytest.raises(SystemExit):
        main(["--bake-off", option, "extreme"], reglages=reglages, fabrique_socle=scripte)

    assert "low, medium ou high" in capsys.readouterr().err


@pytest.mark.parametrize("modele", ["deepseek/flash@", "@deepinfra", "a/b@c@d"])
def test_un_hebergeur_mal_ecrit_est_refuse_avant_tout_appel(reglages, modele, capsys):
    with pytest.raises(SystemExit):
        main(
            ["--bake-off", "--modeles-adequation", modele],
            reglages=reglages,
            fabrique_socle=scripte,
        )

    assert "modele@hebergeur" in capsys.readouterr().err


def test_le_dataset_est_cree_avant_les_passes_et_leur_run_porte_les_deux_modeles(reglages, capsys):
    dataset = DatasetEspion()
    socles = []

    def fabrique(engine, reglages_de_la_passe):
        socles.append(dataset.appels[:])  # le dataset existait déjà quand le socle est monté
        return scripte(engine, reglages_de_la_passe)

    code = main(
        ["--bake-off", "--efforts", "low", "--repetitions", "2", "--nom", "essai"],
        reglages=reglages,
        fabrique_socle=fabrique,
        dataset=dataset,
    )

    assert code == 0
    assert dataset.appels == [16]
    assert socles == [[16], [16]]
    assert "Langfuse" in capsys.readouterr().out


def test_un_dataset_refuse_arrete_la_commande_avant_tout_appel_llm(reglages, capsys):
    dataset = DatasetEspion(panne=httpx.ConnectError("Langfuse injoignable"))
    socles = []

    code = main(
        [],
        reglages=reglages,
        fabrique_socle=lambda *a: socles.append(a),
        dataset=dataset,
    )

    capture = capsys.readouterr()
    assert code == 1
    assert socles == []  # aucun appel LLM n'a été payé
    assert "Langfuse injoignable" in capture.err


def test_un_golden_set_vide_fait_echouer_la_commande(reglages, capsys):
    class DepotVide:
        def golden_set(self):
            from assistant_emploi.depot.fichiers import GoldenSet

            return GoldenSet(offres=[], illisibles=["casse"])

    code = main([], reglages=reglages, depot=DepotVide(), fabrique_socle=scripte)

    assert code == 1
    assert "golden set vide" in capsys.readouterr().err


def test_le_prefixe_par_defaut_des_runs_est_unique_meme_dans_la_meme_seconde():
    # Deux campagnes au même nom fusionneraient dans une seule expérience Langfuse.
    prefixes = {prefixe_par_defaut() for _ in range(20)}

    assert len(prefixes) == 20
    assert all(p.startswith("campagne-") for p in prefixes)


def test_chaque_passe_note_ses_offres_et_son_run_dans_langfuse(reglages, traces_exportees, capsys):
    dataset = DatasetEspion()

    code = main(
        ["--bake-off", "--efforts", "low", "--repetitions", "2", "--nom", "essai"],
        reglages=reglages,
        fabrique_socle=scripte,
        dataset=dataset,
    )

    sortie = capsys.readouterr().out
    assert code == 0
    assert len(dataset.lots) == 2  # un lot par passe, envoyé dès la fin de la passe
    racines = {
        format(s.context.span_id, "016x")
        for s in traces_exportees.get_finished_spans()
        if s.name == "evaluation_matching"
    }
    for lot in dataset.lots:
        par_offre = {s["observationId"] for s in lot if "observationId" in s}
        assert par_offre <= racines
        assert len(par_offre) == 16
        assert any(s["name"] == "rappel_go" and "datasetRunId" in s for s in lot)
    assert "2 runs d'expérience exportés vers Langfuse (dataset golden-set), notés" in sortie


def test_des_scores_refuses_n_arretent_pas_la_campagne(reglages, traces_exportees, capsys):
    dataset = DatasetEspion(panne_scores=httpx.ConnectError("Langfuse injoignable"))

    code = main(["--nom", "essai"], reglages=reglages, fabrique_socle=scripte, dataset=dataset)

    capture = capsys.readouterr()
    assert code == 0  # la passe est payée : son rapport s'imprime quand même
    assert "Rappel sur go" in capture.out
    assert "Scores Langfuse non envoyés pour le run essai-" in capture.err
    assert "Langfuse injoignable" in capture.err
    assert "1 runs sans scores" in capture.out
