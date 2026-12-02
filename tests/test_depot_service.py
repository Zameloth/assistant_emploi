"""Le cœur du service Dépôt sur un dépôt git nu local, qui joue le rôle du Dépôt emploi distant.

Un second clone, « le poste de Théo », pousse en parallèle comme Théo le fait (ADR 0001).
"""

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.factice import creer_depot_distant
from assistant_emploi.depot.fichiers import load_attentes
from assistant_emploi.depot.service import EcrituresBloquees, ServiceDepot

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


@pytest.fixture
def poste(distant, tmp_path) -> Path:
    """Le poste de Théo : un autre clone, qui pousse sans passer par le service."""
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

    commit = service.ecrire("Rien", _remplacer("attentes.yaml", identique))

    assert commit == tete
    assert _git(poste, "log", "-1", "--format=%s").strip() == "Dépôt initial"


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


def _provoquer_un_conflit(service: ServiceDepot, poste: Path, distant: Path) -> None:
    """Un commit du service reste local, Théo pousse un changement contraire, puis on tire."""
    with _pushs_refuses(distant):
        service.ecrire("Seuil à 70", _remplacer("attentes.yaml", _attentes_avec_seuil(70)))
    _pousser_depuis_le_poste(poste, "attentes.yaml", _attentes_avec_seuil(65))
    service.synchroniser()


def test_un_conflit_au_rebase_bloque_les_ecritures_sans_rien_perdre(service, poste, distant):
    _provoquer_un_conflit(service, poste, distant)

    assert "attentes.yaml" in service.etat().conflit
    with pytest.raises(EcrituresBloquees):
        service.ecrire("Note", _remplacer("CLAUDE.md", "Note\n"))
    assert service.attentes().seuil_alerte_immediate == 70
    assert _lire_sur_le_poste(poste, "attentes.yaml") == _attentes_avec_seuil(65)
    assert _lire_sur_le_poste(poste, "CLAUDE.md") != "Note\n"


def test_un_conflit_au_rebase_est_expose_par_healthz_et_par_une_metrique(service, poste, distant):
    api = TestClient(create_app(service))

    _provoquer_un_conflit(service, poste, distant)

    sante = api.get("/healthz")
    assert sante.status_code == 503
    assert sante.json()["status"] == "conflit"
    assert "attentes.yaml" in sante.json()["detail"]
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
