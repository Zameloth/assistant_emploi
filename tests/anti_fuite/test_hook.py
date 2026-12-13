import base64
import subprocess
from pathlib import Path

import pytest

from assistant_emploi.anti_fuite import hook

RACINE = Path(__file__).resolve().parents[2]

# Même structure et mêmes macros que le vrai Dépôt emploi, valeurs inventées.
PROFIL_TEX = r"""
\documentclass{article}
\newcommand{\nom}{Jeanne Dupont-Léveillé}
\newcommand{\email}{jeanne.dupont@gmail.com}
\newcommand{\telephone}{06 12 34 56 78}
\newcommand{\linkedin}{https://www.linkedin.com/in/jeanne-fictive-42}
\newcommand{\github}{https://github.com/jfictive42}
\newcommand{\villeperso}{Montreuil}
\begin{document}
\end{document}
"""

INVENTAIRE_MD = """\
# Inventaire des candidatures (fictif)

Entreprise : texte libre qui n'est pas une entrée.

| Entreprise | Date | Statut |
|---|---|---|
| Zorglub Industries (groupe, filiale) | 2026-01-05 | refus |
| Alterna | 2026-02-10 | sans réponse |
| BanqueDesBrumes | 2026-03-01 | entretien |

- **Machin SA** : sans réponse
"""


@pytest.fixture
def depot(tmp_path):
    depot = tmp_path / "emploi"
    (depot / "Candidatures" / "BanqueDesBrumes_2026-03-01").mkdir(parents=True)
    (depot / "Candidatures" / "Alterna_2026-02-10").mkdir(parents=True)
    (depot / "Candidatures" / "INVENTAIRE.md").write_text(INVENTAIRE_MD, encoding="utf-8")
    (depot / "lettre_motivation").mkdir()
    (depot / "lettre_motivation" / "profil.tex").write_text(PROFIL_TEX, encoding="utf-8")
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


def _refuse(repo, depot, cache, contenu):
    _git(repo, "reset", "-q")
    _indexer(repo, contenu, nom="essai.md")
    return _lancer(repo, depot, cache) == 1


def test_commit_sain_passe_sans_avertissement(repo, depot, cache, capsys):
    _indexer(repo, "def f():\n    return 1\n")

    assert _lancer(repo, depot, cache) == 0
    assert capsys.readouterr().err == ""


def test_refuse_une_identite_du_profil(repo, depot, cache, capsys):
    _indexer(repo, "auteur: Jeanne Dupont-Léveillé\n")

    assert _lancer(repo, depot, cache) == 1
    assert "notes.md" in capsys.readouterr().err


def test_ignore_casse_et_accents(repo, depot, cache):
    assert _refuse(repo, depot, cache, "JEANNE DUPONT-LEVEILLE\n")


def test_refuse_le_nom_de_famille_seul_mais_pas_le_prenom_seul(repo, depot, cache):
    assert _refuse(repo, depot, cache, "merci à Dupont-Léveillé\n")
    assert not _refuse(repo, depot, cache, "Jeanne a dit bonjour\n")


@pytest.mark.parametrize(
    "contenu",
    [
        "mail: jeanne.dupont@gmail.com",
        "https://www.linkedin.com/in/jeanne-fictive-42/",
        "github.com/jfictive42",
        "j'habite à Montreuil",
    ],
)
def test_refuse_chaque_macro_du_profil(repo, depot, cache, contenu):
    assert _refuse(repo, depot, cache, contenu + "\n")


@pytest.mark.parametrize(
    "numero", ["06.12.34.56.78", "0612345678", "+33 6 12 34 56 78", "+33 (0)6 12 34 56 78"]
)
def test_refuse_un_telephone_quel_que_soit_son_format(repo, depot, cache, numero):
    assert _refuse(repo, depot, cache, f"tel: {numero}\n")


def test_refuse_une_entreprise_dune_candidature_ou_de_linventaire(repo, depot, cache):
    assert _refuse(repo, depot, cache, "lettre pour la Banque des Brumes\n")
    assert _refuse(repo, depot, cache, "chez ZORGLUB industries\n")
    assert _refuse(repo, depot, cache, "j'ai postulé chez machin sa\n")


def test_en_tete_du_tableau_et_precisions_ne_sont_pas_des_entrees(repo, depot, cache):
    assert not _refuse(repo, depot, cache, "une entreprise quelconque, statut, date\n")
    assert not _refuse(repo, depot, cache, "groupe filiale\n")


def test_pas_de_faux_positif_sur_une_sous_chaine(repo, depot, cache):
    assert not _refuse(repo, depot, cache, "alternance, alternatives, palterna\n")


def test_refuse_un_recruteur_dun_suivi_yaml(repo, depot, cache):
    dossier = depot / "Candidatures" / "Alterna_2026-02-10"
    (dossier / "suivi.yaml").write_text(
        "contacts:\n  - nom: Marie Curieux\n    email: marie.c@alterna.example\n    vu: true\n",
        encoding="utf-8",
    )
    assert _refuse(repo, depot, cache, "contact: marie.c@alterna.example\n")
    assert _refuse(repo, depot, cache, "Marie Curieux\n")


def test_un_booleen_de_suivi_yaml_nest_pas_une_entree(repo, depot, cache):
    dossier = depot / "Candidatures" / "Alterna_2026-02-10"
    (dossier / "suivi.yaml").write_text("contacts:\n  - nom: Marie Curieux\n    vu: true\n")

    assert not _refuse(repo, depot, cache, "c'est true\n")


def test_suivi_yaml_sans_contacts_ne_casse_rien(repo, depot, cache):
    dossier = depot / "Candidatures" / "Alterna_2026-02-10"
    (dossier / "suivi.yaml").write_text("etat: envoyee\n", encoding="utf-8")

    assert not _refuse(repo, depot, cache, "rien\n")


def test_une_ligne_ajoutee_qui_commence_par_deux_plus_est_controlee(repo, depot, cache):
    assert _refuse(repo, depot, cache, "++ Jeanne Dupont-Léveillé\n")


def test_ne_regarde_que_les_lignes_ajoutees(repo, depot, cache):
    (repo / "ancien.md").write_text("Alterna\n", encoding="utf-8")
    _git(repo, "add", "ancien.md")
    _git(repo, "commit", "-q", "-m", "ancien")
    _indexer(repo, "rien à signaler\n", nom="autre.md")

    assert _lancer(repo, depot, cache) == 0


def test_sans_depot_emploi_passe_avec_avertissement(repo, tmp_path, cache, capsys):
    _indexer(repo, "Jeanne Dupont-Léveillé\n")

    assert _lancer(repo, tmp_path / "absent", cache) == 0
    assert "avertissement" in capsys.readouterr().err.lower()


@pytest.mark.parametrize(
    ("source", "contenu"),
    [
        ("lettre_motivation/profil.tex", None),
        ("Candidatures/INVENTAIRE.md", None),
        ("lettre_motivation/profil.tex", "\\documentclass{article}\n"),
        ("Candidatures/INVENTAIRE.md", "# Vide\n"),
    ],
)
def test_avertit_sans_echouer_quand_une_source_manque_ou_est_vide(
    repo, depot, cache, capsys, source, contenu
):
    if contenu is None:
        (depot / source).unlink()
    else:
        (depot / source).write_text(contenu, encoding="utf-8")
    _indexer(repo, "rien\n")

    assert _lancer(repo, depot, cache) == 0
    erreur = capsys.readouterr().err
    assert "avertissement" in erreur.lower()
    assert Path(source).name in erreur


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


def test_l_url_du_depot_public_lui_meme_n_est_pas_une_fuite(repo, depot, cache):
    # Le compte GitHub du profil possède le dépôt public : ses liens d'issues sont publics.
    _git(repo, "remote", "add", "origin", "git@github.com:jfictive42/assistant.git")

    assert not _refuse(
        repo, depot, cache, "voir https://github.com/jfictive42/assistant/issues/3\n"
    )
    assert _refuse(repo, depot, cache, "écrire à jeanne.dupont@gmail.com\n")


def test_sans_remote_le_profil_github_reste_interdit(repo, depot, cache):
    assert _refuse(repo, depot, cache, "https://github.com/jfictive42\n")


def test_refuse_un_terme_interdit_code_en_base64url_sans_jamais_l_afficher(
    repo, depot, cache, capsys
):
    # Un lien de suivi copié d'un vrai email : son dernier segment code l'adresse du destinataire.
    texte = "jeanne.dupont@gmail.com\U0001faa2https://www.hellowork.com/fr-fr/emplois/1.html"
    charge = base64.urlsafe_b64encode(texte.encode()).decode().rstrip("=")
    _indexer(repo, f"lien: https://emails.hellowork.com/clic/u/3/s/{charge}\n")

    assert _lancer(repo, depot, cache) == 1
    erreur = capsys.readouterr().err
    assert "notes.md:1:" in erreur
    assert "jeanne" not in erreur.lower() and charge not in erreur
