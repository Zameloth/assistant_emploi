"""La commande `python -m assistant_emploi.evaluation.eval_matching` (`make eval`, #69) : elle lit
le golden set du Dépôt, passe les Offres dans le pipeline et imprime le rapport. Ici sur le
persona synthétique, avec le modèle scripté de `campagne_support` à la place du LLM."""

import httpx
import pytest
from campagne_support import ModelesScriptes

from assistant_emploi.config import Settings
from assistant_emploi.evaluation.eval_matching import main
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


class ExperienceEspion:
    def __init__(self, panne: Exception | None = None):
        self.passes = []
        self.panne = panne

    def enregistrer(self, passe, offres):
        if self.panne:
            raise self.panne
        self.passes.append((passe.nom_du_run, len(offres)))


def test_la_commande_imprime_les_metriques_et_le_seuil_a_reporter_a_la_main(reglages, capsys):
    code = main([], reglages=reglages, fabrique_socle=scripte)

    sortie = capsys.readouterr().out
    assert code == 0
    assert "16 Offres mesurées, 0 sans texte complet (comptées à part)" in sortie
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
        ["--bake-off", "--modeles", "modele/a", "--efforts", "low,high", "--repetitions", "2"],
        reglages=reglages,
        fabrique_socle=scripte,
    )

    sortie = capsys.readouterr().out
    assert code == 0
    assert "Configuration modele/a, effort low : 2 répétitions" in sortie
    assert "Configuration modele/a, effort high : 2 répétitions" in sortie
    assert "Rappel sur go : 66,7 % ± 0,0 (de 66,7 % à 66,7 %)" in sortie
    assert "Seuil de l'Alerte immédiate : 92,7 ± 0,0" in sortie


def test_chaque_passe_va_dans_langfuse_sous_un_run_nomme(reglages, capsys):
    experience = ExperienceEspion()

    main(
        [
            "--bake-off",
            "--modeles",
            "m",
            "--efforts",
            "low",
            "--repetitions",
            "2",
            "--nom",
            "essai",
        ],
        reglages=reglages,
        fabrique_socle=scripte,
        experience=experience,
    )

    assert experience.passes == [("essai-m-low-r1", 16), ("essai-m-low-r2", 16)]


def test_un_langfuse_en_panne_n_efface_pas_le_rapport_mais_fait_echouer_la_commande(
    reglages, capsys
):
    experience = ExperienceEspion(panne=httpx.ConnectError("Langfuse injoignable"))

    code = main([], reglages=reglages, fabrique_socle=scripte, experience=experience)

    capture = capsys.readouterr()
    assert code == 1
    assert "Rappel sur go : 66,7 %" in capture.out
    assert "Langfuse injoignable" in capture.err


def test_un_golden_set_vide_fait_echouer_la_commande(reglages, capsys, monkeypatch):
    class DepotVide:
        def golden_set(self):
            from assistant_emploi.depot.fichiers import GoldenSet

            return GoldenSet(offres=[], illisibles=["casse"])

    code = main([], reglages=reglages, depot=DepotVide(), fabrique_socle=scripte)

    assert code == 1
    assert "golden set vide" in capsys.readouterr().err
