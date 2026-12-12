"""La commande `python -m assistant_emploi.evaluation.campagne_matching` (`make eval`, #69) : lit
le golden set du Dépôt, passe les Offres dans le pipeline et imprime le rapport. Ici sur le
persona synthétique, avec le modèle scripté de `campagne_support` à la place du LLM."""

import httpx
import pytest
from campagne_support import ModelesScriptes

from assistant_emploi.config import Settings
from assistant_emploi.evaluation.campagne_matching import main, prefixe_par_defaut
from assistant_emploi.evaluation.langfuse_campagne import DatasetCree
from assistant_emploi.llm import Etage, JournalCouts, SocleLLM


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
    def __init__(self, panne: Exception | None = None):
        self.appels = []
        self.panne = panne

    def preparer(self, offres):
        if self.panne:
            raise self.panne
        self.appels.append(len(offres))
        return DatasetCree(nom="golden-set", id="dataset-1")


def test_la_commande_imprime_les_metriques_et_le_seuil_a_reporter_a_la_main(reglages, capsys):
    code = main([], reglages=reglages, fabrique_socle=scripte)

    sortie = capsys.readouterr().out
    assert code == 0
    assert "16 Offres mesurées, 0 sans texte complet, 0 échecs de sortie (comptés à part)" in sortie
    assert "Pré-tri : prompt v1, modèle anthropic/claude-haiku-5.5, effort low" in sortie
    assert (
        "Adéquation complète : prompt v1, modèle anthropic/claude-sonnet-5.5, effort low" in sortie
    )
    assert "Seuil d'Alerte immédiate actuel (attentes.yaml) : 80,0" in sortie
    assert "Fausse élimination du Pré-tri : 16,7 %" in sortie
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
    assert "Configuration Pré-tri modele/a, Adéquation complète modele/c, effort low :" in sortie
    assert "Configuration Pré-tri modele/a, Adéquation complète modele/d, effort high :" in sortie
    assert "Rappel sur go : 66,7 % ± 0,0 (de 66,7 % à 66,7 %)" in sortie
    assert "Seuil de l'Alerte immédiate : 92,7 ± 0,0" in sortie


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
