"""Le cœur du service Dépôt sur un dépôt git nu local, qui joue le rôle du Dépôt emploi distant.

Un second clone, « le poste de l'utilisateur », pousse en parallèle comme l'utilisateur le fait (ADR
0001).
"""

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.factice import creer_depot_distant, depot_factice
from assistant_emploi.depot.fichiers import load_attentes
from assistant_emploi.depot.port import CandidatureInconnue
from assistant_emploi.depot.service import (
    CloneInvalide,
    CommandeGitEchouee,
    EcrituresBloquees,
    ServiceDepot,
)

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


def _git(dossier: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=Poste", "-c", "user.email=poste@example.com", *arguments],
        cwd=dossier,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def distant(tmp_path) -> Path:
    return creer_depot_distant(PERSONA, tmp_path / "distant.git")


@pytest.fixture
def service(distant, tmp_path) -> ServiceDepot:
    return ServiceDepot.ouvrir(tmp_path / "clone", distant)


def test_le_premier_demarrage_clone_le_depot_dans_un_volume_vide(distant, tmp_path):
    volume = tmp_path / "volume"
    volume.mkdir()

    service = ServiceDepot.ouvrir(volume, distant)

    assert service.attentes() == load_attentes(PERSONA / "attentes.yaml")


def _fichier_sans_git(volume: Path) -> None:
    (volume / "attentes.yaml").write_text("poids: {}\n", encoding="utf-8")


def _clone_interrompu(volume: Path) -> None:
    (volume / ".git" / "objects").mkdir(parents=True)


@pytest.mark.parametrize("abimer", [_fichier_sans_git, _clone_interrompu])
def test_un_volume_non_vide_sans_clone_valide_est_refuse_clairement(abimer, distant, tmp_path):
    volume = tmp_path / "volume"
    volume.mkdir()
    abimer(volume)

    with pytest.raises(CloneInvalide, match=str(volume)):
        ServiceDepot.ouvrir(volume, distant)


def test_un_distant_qui_ne_repond_pas_donne_une_erreur_et_libere_le_verrou(distant, tmp_path):
    transport_bloque = {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "protocol.ext.allow",
        "GIT_CONFIG_VALUE_0": "always",
    }
    service = ServiceDepot.ouvrir(tmp_path / "clone", distant, transport_bloque, timeout=0.5)
    _git(tmp_path / "clone", "remote", "set-url", "origin", "ext::sleep 30")
    debut = time.monotonic()

    with pytest.raises(CommandeGitEchouee, match="délai"):
        service.synchroniser()

    assert time.monotonic() - debut < 5
    assert service.attentes() == load_attentes(PERSONA / "attentes.yaml")


@pytest.fixture
def poste(distant, tmp_path) -> Path:
    """Le poste de l'utilisateur : un autre clone, qui pousse sans passer par le service."""
    _git(tmp_path, "clone", str(distant), "poste")
    return tmp_path / "poste"


def _pousser_depuis_le_poste(poste: Path, chemin: str, contenu: str) -> None:
    (poste / chemin).write_text(contenu, encoding="utf-8")
    _git(poste, "commit", "--all", "--message", f"Poste : {chemin}")
    _git(poste, "push")


def _attentes_avec_seuil(seuil: int) -> str:
    source = (PERSONA / "attentes.yaml").read_text(encoding="utf-8")
    return source.replace("seuil_alerte_immediate: 80", f"seuil_alerte_immediate: {seuil}")


def test_synchroniser_tire_ce_que_theo_a_pousse(service, poste):
    _pousser_depuis_le_poste(poste, "attentes.yaml", _attentes_avec_seuil(65))

    service.synchroniser()

    assert service.attentes().seuil_alerte_immediate == 65


def _remplacer(chemin: str, contenu: str):
    """Une modification pour `ecrire` : remplace un fichier, et le désigne pour le commit."""

    def modification(racine: Path) -> list[str]:
        (racine / chemin).write_text(contenu, encoding="utf-8")
        return [chemin]

    return modification


def _lire_sur_le_poste(poste: Path, chemin: str) -> str:
    _git(poste, "pull")
    return (poste / chemin).read_text(encoding="utf-8")


def test_une_ecriture_est_commitee_et_poussee_par_dessus_ce_que_theo_a_pousse(service, poste):
    _pousser_depuis_le_poste(poste, "CLAUDE.md", "Règles du poste\n")

    service.ecrire("Seuil abaissé", _remplacer("attentes.yaml", _attentes_avec_seuil(70)))

    assert _lire_sur_le_poste(poste, "attentes.yaml") == _attentes_avec_seuil(70)
    assert _lire_sur_le_poste(poste, "CLAUDE.md") == "Règles du poste\n"
    assert _git(poste, "log", "-1", "--format=%s").strip() == "Seuil abaissé"


def test_une_ecriture_sans_changement_ne_cree_pas_de_commit(service, poste):
    tete = service.modifications_depuis(None).tete
    identique = (PERSONA / "attentes.yaml").read_text(encoding="utf-8")

    ecriture = service.ecrire("Rien", _remplacer("attentes.yaml", identique))

    assert ecriture.commit == tete
    assert _git(poste, "log", "-1", "--format=%s").strip() == "Dépôt initial"


def test_une_modification_qui_ne_designe_aucun_chemin_ne_commite_pas_les_brouillons(
    service, poste, tmp_path
):
    brouillon = tmp_path / "clone" / "cv" / "cv_fr_brouillon.tex"
    brouillon.write_text("% brouillon\n", encoding="utf-8")

    service.ecrire("Rien", lambda racine: [])

    _git(poste, "pull")
    assert not (poste / "cv" / "cv_fr_brouillon.tex").exists()
    assert _git(poste, "log", "-1", "--format=%s").strip() == "Dépôt initial"
    assert brouillon.read_text(encoding="utf-8") == "% brouillon\n"


def test_une_modification_qui_echoue_ne_laisse_rien_dans_le_clone(service, poste, tmp_path):
    clone = tmp_path / "clone"
    brouillon = clone / "cv" / "cv_fr_brouillon.tex"
    brouillon.write_text("% brouillon\n", encoding="utf-8")

    def modification_cassee(racine: Path) -> list[str]:
        (racine / "attentes.yaml").write_text("poids: [\n", encoding="utf-8")
        (racine / "notes.md").write_text("à moitié écrit\n", encoding="utf-8")
        raise RuntimeError("modification interrompue")

    with pytest.raises(RuntimeError):
        service.ecrire("Cassée", modification_cassee)

    assert service.attentes() == load_attentes(PERSONA / "attentes.yaml")
    assert not (clone / "notes.md").exists()
    assert brouillon.read_text(encoding="utf-8") == "% brouillon\n"
    service.ecrire("Note", _remplacer("CLAUDE.md", "Note\n"))
    assert _lire_sur_le_poste(poste, "CLAUDE.md") == "Note\n"


def _ajouter_une_ligne(chemin: str, ligne: str):
    """Une modification lente qui lit puis réécrit le fichier : sans verrou, une ligne se perd."""

    def modification(racine: Path) -> list[str]:
        avant = (racine / chemin).read_text(encoding="utf-8")
        time.sleep(0.2)
        (racine / chemin).write_text(avant + ligne, encoding="utf-8")
        return [chemin]

    return modification


def test_deux_ecritures_concurrentes_sont_serialisees_par_le_verrou(service, poste):
    with ThreadPoolExecutor(max_workers=2) as executeur:
        ecritures = [
            executeur.submit(service.ecrire, f"Note {n}", _ajouter_une_ligne("CLAUDE.md", f"{n}\n"))
            for n in ("une", "deux")
        ]
        for ecriture in ecritures:
            ecriture.result()

    contenu = _lire_sur_le_poste(poste, "CLAUDE.md")
    assert contenu.endswith(("une\ndeux\n", "deux\nune\n"))
    messages = _git(poste, "log", "-2", "--format=%s").splitlines()
    assert sorted(messages) == ["Note deux", "Note une"]


@contextmanager
def _pushs_refuses(distant: Path):
    """Le distant refuse tout push, comme un réseau coupé : le commit reste local."""
    hook = distant / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    try:
        yield
    finally:
        hook.unlink()


def test_un_push_refuse_laisse_le_commit_en_attente_jusqu_a_la_synchronisation(
    service, poste, distant
):
    api = TestClient(create_app(service))

    with _pushs_refuses(distant):
        ecriture = service.ecrire("Note", _remplacer("CLAUDE.md", "Note\n"))

    assert not ecriture.poussee
    assert service.etat().commits_en_attente == 1
    assert "depot_commits_en_attente 1" in api.get("/metrics").text.splitlines()
    service.synchroniser()
    assert service.etat().commits_en_attente == 0
    _git(poste, "pull")
    assert _git(poste, "log", "-1", "--format=%H").strip() == ecriture.commit


def test_un_push_double_par_theo_est_rebase_et_repousse_aussitot(service, poste):
    def modification_pendant_que_theo_pousse(racine: Path) -> list[str]:
        _pousser_depuis_le_poste(poste, "CLAUDE.md", "Règles du poste\n")
        return _remplacer("attentes.yaml", _attentes_avec_seuil(70))(racine)

    ecriture = service.ecrire("Seuil à 70", modification_pendant_que_theo_pousse)

    assert ecriture.poussee
    assert _lire_sur_le_poste(poste, "attentes.yaml") == _attentes_avec_seuil(70)
    assert _lire_sur_le_poste(poste, "CLAUDE.md") == "Règles du poste\n"


def test_une_ecriture_doublee_par_un_changement_contraire_est_sauvee_sur_la_branche(service, poste):
    def modification_pendant_que_theo_pousse(racine: Path) -> list[str]:
        _pousser_depuis_le_poste(poste, "attentes.yaml", _attentes_avec_seuil(65))
        return _remplacer("attentes.yaml", _attentes_avec_seuil(70))(racine)

    ecriture = service.ecrire("Seuil à 70", modification_pendant_que_theo_pousse)

    assert not ecriture.poussee
    branche = service.etat().branche_conflit
    _git(poste, "fetch")
    assert _git(poste, "rev-parse", f"origin/{branche}").strip() == ecriture.commit


def _provoquer_un_conflit(service: ServiceDepot, poste: Path, distant: Path) -> None:
    """Un commit du service reste local, l'utilisateur pousse un changement contraire, puis on
    tire."""
    with _pushs_refuses(distant):
        service.ecrire("Seuil à 70", _remplacer("attentes.yaml", _attentes_avec_seuil(70)))
    _pousser_depuis_le_poste(poste, "attentes.yaml", _attentes_avec_seuil(65))
    service.synchroniser()


def test_un_conflit_au_rebase_sauve_les_commits_sur_une_branche_et_suit_theo(
    service, poste, distant
):
    _provoquer_un_conflit(service, poste, distant)

    branche = service.etat().branche_conflit
    assert branche.startswith("assistant/conflit-")
    assert service.attentes().seuil_alerte_immediate == 65
    _git(poste, "fetch")
    sauve = _git(poste, "show", f"origin/{branche}:attentes.yaml")
    assert sauve == _attentes_avec_seuil(70)
    with pytest.raises(EcrituresBloquees):
        service.ecrire("Note", _remplacer("CLAUDE.md", "Note\n"))
    assert _lire_sur_le_poste(poste, "CLAUDE.md") != "Note\n"


def test_le_blocage_se_leve_quand_theo_supprime_la_branche_de_conflit(service, poste, distant):
    _provoquer_un_conflit(service, poste, distant)
    _git(poste, "push", "origin", "--delete", service.etat().branche_conflit)

    service.synchroniser()

    assert not service.etat().bloque
    service.ecrire("Note", _remplacer("CLAUDE.md", "Note\n"))
    assert _lire_sur_le_poste(poste, "CLAUDE.md") == "Note\n"


def test_le_blocage_se_leve_quand_theo_fusionne_la_branche_de_conflit(service, poste, distant):
    _provoquer_un_conflit(service, poste, distant)
    branche = service.etat().branche_conflit
    _git(poste, "fetch")
    with pytest.raises(subprocess.CalledProcessError):
        _git(poste, "merge", f"origin/{branche}")
    _git(poste, "checkout", "--theirs", "attentes.yaml")
    _git(poste, "commit", "--all", "--no-edit")
    _git(poste, "push")

    service.synchroniser()

    assert not service.etat().bloque
    assert service.attentes().seuil_alerte_immediate == 70


def test_sans_push_de_la_branche_de_conflit_le_clone_reste_bloque_sans_reset(
    service, poste, distant
):
    with _pushs_refuses(distant):
        service.ecrire("Seuil à 70", _remplacer("attentes.yaml", _attentes_avec_seuil(70)))
    _pousser_depuis_le_poste(poste, "attentes.yaml", _attentes_avec_seuil(65))

    with _pushs_refuses(distant):
        service.synchroniser()

    assert service.etat().bloque
    assert service.attentes().seuil_alerte_immediate == 70
    service.synchroniser()
    branche = service.etat().branche_conflit
    assert service.attentes().seuil_alerte_immediate == 65
    _git(poste, "fetch")
    assert _git(poste, "show", f"origin/{branche}:attentes.yaml") == _attentes_avec_seuil(70)


def test_un_conflit_n_affecte_pas_la_vivacite_et_se_lit_dans_etat_et_les_metriques(
    service, poste, distant
):
    api = TestClient(create_app(service))

    _provoquer_un_conflit(service, poste, distant)

    sante = api.get("/healthz")
    assert sante.status_code == 200
    assert sante.json() == {"status": "ok"}
    etat = api.get("/etat").json()
    assert etat["bloque"] is True
    assert etat["branche_conflit"] == service.etat().branche_conflit
    assert "depot_ecritures_bloquees 1" in api.get("/metrics").text.splitlines()


SUIVI_LUMEN = "Candidatures/Lumen-Analytics_2026-10-14/suivi.yaml"


def test_les_fichiers_modifies_depuis_un_commit_donnent_ce_qu_il_faut_reconstruire(service, poste):
    connu = service.modifications_depuis(None)
    suivi = (poste / SUIVI_LUMEN).read_text(encoding="utf-8")
    _pousser_depuis_le_poste(
        poste, SUIVI_LUMEN, suivi + "  - date: 2026-11-20\n    type: relance\n"
    )
    _pousser_depuis_le_poste(poste, "CLAUDE.md", "Règles du poste\n")
    service.synchroniser()

    modifications = service.modifications_depuis(connu.tete)

    assert SUIVI_LUMEN in connu.chemins and "attentes.yaml" in connu.chemins
    assert modifications.chemins == ["CLAUDE.md", SUIVI_LUMEN]
    assert modifications.tete != connu.tete
    assert service.modifications_depuis(modifications.tete).chemins == []


def test_une_suppression_et_un_renommage_sont_distingues_des_modifications(service, poste):
    connu = service.modifications_depuis(None).tete
    _git(poste, "rm", "--quiet", "projets/detection_anomalies_capteurs.md")
    _git(poste, "mv", "projets/assistant_recherche_documentaire.md", "projets/rag.md")
    _git(poste, "commit", "--message", "Fiches projet réorganisées")
    _git(poste, "push")
    service.synchroniser()

    modifications = service.modifications_depuis(connu)

    assert modifications.chemins == ["projets/rag.md"]
    assert modifications.supprimes == [
        "projets/assistant_recherche_documentaire.md",
        "projets/detection_anomalies_capteurs.md",
    ]


def test_le_service_lit_le_claude_md_du_depot(tmp_path):
    service = depot_factice(PERSONA, tmp_path)

    texte = service.claude_md()

    assert texte == (PERSONA / "CLAUDE.md").read_text(encoding="utf-8")


def test_le_service_cherche_une_fiche_projet_et_un_suivi_par_cle(tmp_path):
    service = depot_factice(PERSONA, tmp_path)

    assert service.fiche_projet("detection_anomalies_capteurs").titre.startswith("Détection")
    assert service.fiche_projet("inexistante") is None
    assert service.suivi("Lumen-Analytics_2026-10-14").offre.entreprise == "Lumen Analytics"
    with pytest.raises(CandidatureInconnue):
        service.suivi("inexistante")


def test_le_service_lit_le_profil_dans_chaque_langue(tmp_path):
    service = depot_factice(PERSONA, tmp_path)

    assert service.profil("fr") == (PERSONA / "cv" / "fr_content.tex").read_text(encoding="utf-8")
    assert service.profil("en") == (PERSONA / "cv" / "eng_content.tex").read_text(encoding="utf-8")


def _supprimer_les_candidatures(poste: Path) -> None:
    _git(poste, "rm", "-r", "-q", "Candidatures")
    _git(poste, "commit", "-q", "-m", "Candidatures vidées")
    _git(poste, "push", "-q")


def test_candidatures_existe_toujours_dans_le_clone_a_l_ouverture(distant, poste, tmp_path):
    """Le navigateur supervisé en monte ce sous-dossier (`subpath`, #64) : un dossier absent fait
    échouer son démarrage, alors que git ne garde pas un dossier vide."""
    _supprimer_les_candidatures(poste)

    service = ServiceDepot.ouvrir(tmp_path / "clone", distant)

    assert (tmp_path / "clone" / "Candidatures").is_dir()
    assert service.clone_valide()


def test_candidatures_survit_a_une_synchronisation_qui_le_vide(service, poste, tmp_path):
    assert (tmp_path / "clone" / "Candidatures").is_dir()
    _supprimer_les_candidatures(poste)

    service.synchroniser()

    assert (tmp_path / "clone" / "Candidatures").is_dir()


def test_candidatures_survit_a_une_ecriture_apres_un_pull_qui_le_vide(service, poste, tmp_path):
    _supprimer_les_candidatures(poste)

    def modification(racine: Path) -> list[str]:
        (racine / "x.txt").write_text("x")
        return ["x.txt"]

    service.ecrire("Seuil", modification)

    assert (tmp_path / "clone" / "Candidatures").is_dir()
