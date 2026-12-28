"""Le cache Postgres des Candidatures, reconstruit depuis les `suivi.yaml` modifiés par un pull.

Le Dépôt emploi distant est un dépôt git nu jetable ; « le poste de l'utilisateur » en est un autre
clone, qui pousse sans passer par le service Dépôt.
"""

import asyncio
import datetime as dt
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from sqlalchemy import update
from sqlalchemy.orm import Session

from assistant_emploi.db import get_engine
from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.factice import creer_depot_distant
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature
from assistant_emploi.depot.service import ServiceDepot
from assistant_emploi.suivi.cache import (
    historique_entreprise,
    lire_candidature,
    mettre_a_jour_cache,
)
from assistant_emploi.suivi.models import CandidatureEnCache, CurseurCache
from assistant_emploi.worker import processus
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
LUMEN = "Lumen-Analytics_2026-10-14"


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


@pytest.fixture
def poste(distant, tmp_path) -> Path:
    """Le poste de l'utilisateur : un autre clone du Dépôt emploi."""
    _git(tmp_path, "clone", str(distant), "poste")
    return tmp_path / "poste"


def _pousser_depuis_le_poste(poste: Path, chemin: str, contenu: str) -> None:
    fichier = poste / chemin
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(contenu, encoding="utf-8")
    _git(poste, "add", "--all")
    _git(poste, "commit", "--message", f"Poste : {chemin}")
    _git(poste, "push")


def _suivi_lumen_refuse() -> str:
    suivi = (PERSONA / "Candidatures" / LUMEN / "suivi.yaml").read_text(encoding="utf-8")
    return suivi.replace("etat: envoyee", "etat: refusee") + (
        "  - date: 2026-12-02\n    type: changement_etat\n    vers: refusee\n"
    )


def _lire(engine, dossier: str):
    with Session(engine) as session:
        return lire_candidature(session, dossier)


def test_une_modification_de_suivi_poussee_par_theo_apparait_dans_le_cache_apres_le_pull(
    service, poste, engine
):
    mettre_a_jour_cache(service, engine)
    assert _lire(engine, LUMEN).etat == "envoyee"

    _pousser_depuis_le_poste(poste, f"Candidatures/{LUMEN}/suivi.yaml", _suivi_lumen_refuse())
    service.synchroniser()
    mettre_a_jour_cache(service, engine)

    candidature = _lire(engine, LUMEN)
    assert candidature.etat == "refusee"
    assert candidature.entreprise == "Lumen Analytics"


def test_une_candidature_supprimee_par_theo_disparait_du_cache(service, poste, engine):
    mettre_a_jour_cache(service, engine)

    _git(poste, "rm", "-r", "--quiet", f"Candidatures/{LUMEN}")
    _git(poste, "commit", "--message", "Poste : suppression")
    _git(poste, "push")
    service.synchroniser()
    mettre_a_jour_cache(service, engine)

    assert _lire(engine, LUMEN) is None
    assert _lire(engine, "Atelier-Quantique_2026-11-03").etat == "prete"


def test_un_cache_ecrit_par_un_ancien_code_est_relu_en_entier_suppressions_comprises(
    service, poste, engine
):
    mettre_a_jour_cache(service, engine)
    with Session(engine) as session, session.begin():
        session.execute(update(CurseurCache).values(version=1))

    _git(poste, "rm", "-r", "--quiet", f"Candidatures/{LUMEN}")
    _git(poste, "commit", "--message", "Poste : suppression")
    _git(poste, "push")
    service.synchroniser()

    assert mettre_a_jour_cache(service, engine) == 1  # relue sans avoir changé
    assert _lire(engine, LUMEN) is None
    assert mettre_a_jour_cache(service, engine) == 0  # le curseur est à jour


def test_un_historique_reecrit_par_theo_fait_tout_relire(service, poste, engine):
    mettre_a_jour_cache(service, engine)

    # L'utilisateur réécrit l'historique : le commit retenu par le cache n'existe plus.
    _git(poste, "commit", "--amend", "--allow-empty", "--message", "Dépôt initial réécrit")
    _git(poste, "push", "--force")
    _pousser_depuis_le_poste(poste, f"Candidatures/{LUMEN}/suivi.yaml", _suivi_lumen_refuse())
    service.synchroniser()
    # Le clone du service oublie l'ancien historique (ce que fera un `gc` tôt ou tard).
    clone = poste.parent / "clone"
    _git(clone, "reflog", "expire", "--expire=now", "--all")
    _git(clone, "gc", "--prune=now", "--quiet")

    assert mettre_a_jour_cache(service, engine) == 2
    assert _lire(engine, LUMEN).etat == "refusee"


def test_l_historique_chez_une_entreprise_reconnait_son_nom_sous_une_autre_forme(service, engine):
    service.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule="Ingénieur IA", entreprise="Lumen Analytics", source="manuel"
            ),
            date=dt.date(2026, 12, 3),
        )
    )
    mettre_a_jour_cache(service, engine)

    with Session(engine) as session:
        historique = historique_entreprise(session, "LUMEN ANALYTICS SAS")

    assert [(c.dossier, c.etat, c.envoyee_le) for c in historique] == [
        ("Lumen-Analytics_2026-10-14", "envoyee", dt.date(2026, 10, 14)),
        ("Lumen-Analytics_2026-12-03", "en_preparation", None),
    ]


def test_une_offre_sans_entreprise_n_a_pas_d_historique(engine):
    """Une Candidature à une Offre sans entreprise connue (France Travail) a un nom normalisé
    vide : il ne la rapproche pas de toutes les autres Offres sans entreprise."""
    with Session(engine) as session, session.begin():
        session.add(
            CandidatureEnCache(
                dossier="Inconnue_2026-12-03",
                etat="envoyee",
                entreprise="",
                entreprise_normalisee="",
                intitule="Data Scientist",
            )
        )

    with Session(engine) as session:
        assert historique_entreprise(session, "") == []
        assert historique_entreprise(session, "  SAS ") == []


def test_un_suivi_invalide_est_ignore_sans_bloquer_les_autres_candidatures(
    service, poste, engine, caplog
):
    mettre_a_jour_cache(service, engine)
    atelier = "Atelier-Quantique_2026-11-03"
    suivi_atelier = (PERSONA / "Candidatures" / atelier / "suivi.yaml").read_text(encoding="utf-8")

    (poste / "Candidatures" / LUMEN / "suivi.yaml").write_text("etat: [\n", encoding="utf-8")
    _pousser_depuis_le_poste(
        poste,
        f"Candidatures/{atelier}/suivi.yaml",
        suivi_atelier.replace("etat: prete", "etat: abandonnee")
        + "  - date: 2026-12-02\n    type: changement_etat\n    vers: abandonnee\n",
    )
    service.synchroniser()
    mettre_a_jour_cache(service, engine)

    assert _lire(engine, atelier).etat == "abandonnee"
    assert _lire(engine, LUMEN).etat == "envoyee"  # l'ancienne ligne reste
    assert LUMEN in caplog.text

    # Corrigé par l'utilisateur, il est relu à sa prochaine modification.
    _pousser_depuis_le_poste(poste, f"Candidatures/{LUMEN}/suivi.yaml", _suivi_lumen_refuse())
    service.synchroniser()
    mettre_a_jour_cache(service, engine)

    assert _lire(engine, LUMEN).etat == "refusee"


@pytest.fixture
def api_du_depot(service):
    """Le service Dépôt servi en HTTP sur un port local, comme le container `depot`."""
    with socket.socket() as prise:
        prise.bind(("127.0.0.1", 0))
        port = prise.getsockname()[1]
    serveur = uvicorn.Server(
        uvicorn.Config(
            create_app(service),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=1,
        )
    )
    fil = threading.Thread(target=serveur.run, daemon=True)
    fil.start()
    while not serveur.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{port}"
    serveur.should_exit = True
    fil.join()


def test_la_tache_planifiee_remplit_le_cache_par_l_api_du_service_depot(
    api_du_depot, engine, monkeypatch
):
    monkeypatch.setenv("DEPOT_API_URL", api_du_depot)  # DATABASE_URL : fixture `engine`
    get_engine.cache_clear()
    processus.depot_du_processus.cache_clear()
    tache = next(t for t in TACHES_PLANIFIEES if t.nom == "cache_candidatures")

    asyncio.run(tache.executer(None))

    assert _lire(engine, LUMEN).etat == "envoyee"
    get_engine.cache_clear()
    processus.depot_du_processus.cache_clear()
