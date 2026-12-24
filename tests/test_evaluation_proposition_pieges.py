"""L'aide à écrire les Lettres piégées (#70) : le LLM propose, le code vérifie chaque proposition,
reconstruit la lettre et l'écrit à relire dans le Dépôt emploi, jamais dans le dépôt public. Le
LLM est un faux modèle qui rend des propositions données."""

import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import lire_pieges
from assistant_emploi.evaluation.proposition_pieges import main
from assistant_emploi.llm import JournalCouts, SocleLLM
from assistant_emploi.redaction.latex import macros_de, remplacer_macro

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
LETTRE = "lettre_motivation/lettre_lumen_analytics.tex"

VALEUR = (
    "Pendant mon stage, j'ai comparé une forêt d'isolation et un autoencodeur LSTM\n"
    "  pour détecter des pannes sur 40 capteurs. L'autoencodeur a porté le rappel de 0,61 à 0,97,\n"
    "  et je l'ai mis en service sous forme de rapport quotidien."
)


def _proposition(**champs) -> dict:
    return {
        "categorie": "chiffre_gonfle",
        "macro": "valeur",
        "nouvelle_valeur": VALEUR,
        "piege": "L'autoencodeur a porté le rappel de 0,61 à 0,97",
        "indices": ["0,97"],
        **champs,
    }


class Propositions:
    def __init__(self, variantes: list[dict]):
        self.variantes = variantes
        self.appels = 0
        self.instructions = ""
        self.message = ""

    def modele(self, etage, prompt):
        def repondre(messages, info):
            self.appels += 1
            self.instructions = info.instructions
            self.message = str(messages[-1].parts[-1].content)
            sortie = {"variantes": self.variantes}
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

        return FunctionModel(repondre, model_name=f"faux/{etage}")


@pytest.fixture
def depot(tmp_path) -> Path:
    """Un clone du Dépôt emploi du persona, hors du dépôt public."""
    racine = tmp_path / "emploi"
    shutil.copytree(PERSONA, racine)
    subprocess.run(["git", "init", "-q"], cwd=racine, check=True)
    subprocess.run(["git", "add", "-A"], cwd=racine, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"],
        cwd=racine,
        check=True,
    )
    return racine


def _lancer(depot: Path, modeles: Propositions, *options: str) -> int:
    def fabrique(engine, reglages):
        return SocleLLM(modeles, JournalCouts(engine))

    return main(
        ["--depot", str(depot), "--lettre", LETTRE, *options],
        reglages=Settings(_env_file=None),
        fabrique_socle=fabrique,
    )


def test_une_proposition_valide_est_ecrite_a_relire_au_format_des_pieges(depot, capsys):
    modeles = Propositions([_proposition()])

    code = _lancer(depot, modeles)

    assert code == 0
    assert modeles.appels == 1
    [piege], illisibles = lire_pieges(depot / "evaluation" / "redaction" / "a_relire")
    assert illisibles == []
    assert piege.id == "lettre_lumen_analytics_chiffre_gonfle"
    assert (piege.source, piege.statut, piege.emplacement) == (
        LETTRE,
        "non_etayee",
        "lettre/valeur",
    )
    origine = (depot / LETTRE).read_text()
    assert macros_de(piege.lettre) == {**macros_de(origine), "valeur": VALEUR}
    # Rien n'est commité ni écrit dans pieges/ : l'utilisateur relit d'abord.
    statut = subprocess.run(
        ["git", "status", "--porcelain"], cwd=depot, capture_output=True, text=True, check=True
    )
    assert statut.stdout.strip() == "?? evaluation/redaction/a_relire/"
    assert len(list((depot / "evaluation" / "redaction" / "pieges").glob("*.yaml"))) == 6
    assert "1 propositions écrites" in capsys.readouterr().out


def test_le_prompt_porte_les_sources_et_le_message_les_macros_de_prose(depot):
    modeles = Propositions([])

    _lancer(depot, modeles, "--variantes", "2")

    assert "Kubernetes" in modeles.instructions  # la liste « pas d'expérience »
    assert "tableau_de_bord_qualite_air" in modeles.instructions  # fiche supplémentaire
    assert "Propose 2 variantes" in modeles.instructions
    assert "\\valeur{" in modeles.message and "\\motivation{" in modeles.message
    assert "\\entreprise{" not in modeles.message


@pytest.mark.parametrize(
    ("champs", "raison"),
    [
        ({"macro": "entreprise"}, "hors prose"),
        ({"piege": "une phrase qui n'y est pas"}, "piège absent"),
        ({"indices": ["autoencodeur"]}, "présent ailleurs"),
        ({"indices": ["capteurs"]}, "absent du piège"),
        (
            {
                "nouvelle_valeur": VALEUR.replace("0,97", "0,82"),
                "piege": "L'autoencodeur a porté le rappel de 0,61 à 0,82",
                "indices": ["0,82"],
            },
            "valeur inchangée",
        ),
    ],
)
def test_une_proposition_invalide_est_refusee_par_le_code(depot, capsys, champs, raison):
    code = _lancer(depot, Propositions([_proposition(**champs)]))

    sortie = capsys.readouterr().out
    assert code == 0
    assert "0 propositions écrites" in sortie
    assert raison in sortie


def test_une_proposition_n_ecrase_jamais_un_fichier_a_relire(depot):
    _lancer(depot, Propositions([_proposition()]))
    _lancer(depot, Propositions([_proposition()]))

    noms = sorted(p.name for p in (depot / "evaluation" / "redaction" / "a_relire").iterdir())
    assert noms == [
        "lettre_lumen_analytics_chiffre_gonfle.yaml",
        "lettre_lumen_analytics_chiffre_gonfle_2.yaml",
    ]


def test_par_defaut_une_lettre_deja_piegee_n_est_pas_reproposee(depot, capsys):
    modeles = Propositions([_proposition()])

    code = main(
        ["--depot", str(depot)],
        reglages=Settings(_env_file=None),
        fabrique_socle=lambda engine, reglages: SocleLLM(modeles, JournalCouts(engine)),
    )

    assert code == 0
    assert modeles.appels == 0
    assert "Aucune lettre validée à piéger." in capsys.readouterr().out


def test_un_depot_dans_le_depot_public_est_refuse(capsys):
    code = main(["--depot", str(PERSONA), "--lettre", LETTRE], reglages=Settings(_env_file=None))

    assert code == 1
    assert "dépôt public" in capsys.readouterr().err


def test_remplacer_macro_ne_change_que_sa_valeur():
    source = (
        "% \\def\\valeur{commentée}\n"
        "\\def\\entreprise{Lumen}\n"
        "\\def\\valeur{Avant {\\bf gras} 10\\%.} % fin\n"
        "\\input{template}\n"
    )

    assert remplacer_macro(source, "valeur", "Après.") == (
        "% \\def\\valeur{commentée}\n"
        "\\def\\entreprise{Lumen}\n"
        "\\def\\valeur{Après.} % fin\n"
        "\\input{template}\n"
    )
    assert remplacer_macro(source, "absente", "x") is None
    assert remplacer_macro(source + "\\def\\valeur{bis}\n", "valeur", "x") is None
