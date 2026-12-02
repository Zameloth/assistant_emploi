import subprocess
from pathlib import Path

import pytest

from assistant_emploi.anti_fuite import hook

RACINE = Path(__file__).resolve().parents[2]

PROFIL_TEX = r"""
\documentclass{article}
\newcommand{\nom}{Jeanne Dupont-Léveillé}
\email{jeanne.dupont@gmail.com}
\phone{06 12 34 56 78}
\address{12 rue des Lilas, 75011 Paris}
\begin{document}
\end{document}
"""


@pytest.fixture
def depot(tmp_path):
    depot = tmp_path / "emploi"
    (depot / "Candidatures" / "BanqueDeFrance_2026-03-01").mkdir(parents=True)
    (depot / "Candidatures" / "Alten_2026-02-10").mkdir(parents=True)
    (depot / "profil.tex").write_text(PROFIL_TEX)
    return depot


@pytest.fixture
def cache(tmp_path):
    return tmp_path / "cache"


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    return repo


def _git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _indexer(repo, contenu, nom="notes.md"):
    (repo / nom).write_text(contenu, encoding="utf-8")
    _git(repo, "add", nom)


def _lancer(repo, depot, cache):
    env = {"DEPOT_EMPLOI_PATH": str(depot), "ASSISTANT_EMPLOI_CACHE_DIR": str(cache)}
    return hook.main(env=env, cwd=repo)


def test_commit_sain_passe(repo, depot, cache):
    _indexer(repo, "def f():\n    return 1\n")

    assert _lancer(repo, depot, cache) == 0


def test_refuse_une_identite_du_profil(repo, depot, cache, capsys):
    _indexer(repo, "auteur: Jeanne Dupont-Léveillé\n")

    assert _lancer(repo, depot, cache) == 1
    assert "notes.md" in capsys.readouterr().err


def test_ignore_casse_et_accents(repo, depot, cache):
    _indexer(repo, "JEANNE DUPONT-LEVEILLE\n")

    assert _lancer(repo, depot, cache) == 1


def test_refuse_un_telephone_formate_autrement(repo, depot, cache):
    _indexer(repo, "tel: 06.12.34.56.78\n")

    assert _lancer(repo, depot, cache) == 1


def test_refuse_une_entreprise_dune_candidature(repo, depot, cache):
    _indexer(repo, "Exemple de lettre pour la Banque de France\n")

    assert _lancer(repo, depot, cache) == 1


def test_ne_regarde_que_les_lignes_ajoutees(repo, depot, cache):
    (repo / "ancien.md").write_text("Alten\n", encoding="utf-8")
    _git(repo, "add", "ancien.md")
    _git(repo, "commit", "-q", "-m", "ancien")
    _indexer(repo, "rien à signaler\n", nom="autre.md")

    assert _lancer(repo, depot, cache) == 0


def test_refuse_une_entreprise_de_inventaire(repo, depot, cache):
    (depot / "INVENTAIRE.md").write_text(
        "| Entreprise | Statut |\n|---|---|\n| Zorglub Industries | refus |\n\n"
        "- **Machin SA** : sans réponse\n",
        encoding="utf-8",
    )
    _indexer(repo, "j'ai postulé chez machin sa\n", nom="a.md")
    assert _lancer(repo, depot, cache) == 1

    _git(repo, "reset", "-q")
    _indexer(repo, "chez ZORGLUB industries\n", nom="b.md")
    assert _lancer(repo, depot, cache) == 1


def test_refuse_un_recruteur_dun_suivi_yaml(repo, depot, cache):
    dossier = depot / "Candidatures" / "Alten_2026-02-10"
    (dossier / "suivi.yaml").write_text(
        "contacts:\n  - nom: Marie Curieux\n    email: marie.curieux@alten.example\n",
        encoding="utf-8",
    )
    _indexer(repo, "contact: marie.curieux@alten.example\n", nom="a.md")
    assert _lancer(repo, depot, cache) == 1

    _git(repo, "reset", "-q")
    _indexer(repo, "Marie Curieux\n", nom="b.md")
    assert _lancer(repo, depot, cache) == 1


def test_suivi_yaml_sans_contacts_ne_casse_rien(repo, depot, cache):
    dossier = depot / "Candidatures" / "Alten_2026-02-10"
    (dossier / "suivi.yaml").write_text("etat: envoyee\n", encoding="utf-8")
    _indexer(repo, "rien\n")

    assert _lancer(repo, depot, cache) == 0


def test_sans_depot_emploi_passe_avec_avertissement(repo, tmp_path, cache, capsys):
    _indexer(repo, "Jeanne Dupont-Léveillé\n")

    assert _lancer(repo, tmp_path / "absent", cache) == 0
    assert "avertissement" in capsys.readouterr().err.lower()


def test_la_liste_est_ecrite_dans_le_cache_hors_du_depot(repo, depot, cache):
    _indexer(repo, "rien\n")

    _lancer(repo, depot, cache)

    liste = hook.chemin_liste_interdite({"ASSISTANT_EMPLOI_CACHE_DIR": str(cache)})
    assert liste.is_file()
    assert "dupont" in liste.read_text().lower()
    assert not liste.is_relative_to(repo)
    statut = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    assert statut.strip() == "A  notes.md"


def test_chemin_par_defaut_hors_du_depot_du_code():
    liste = hook.chemin_liste_interdite({})

    assert liste.is_relative_to(Path.home() / ".cache" / "assistant-emploi")
    assert not liste.is_relative_to(RACINE)
