"""Les écritures de `entreprises_cibles.yaml` par le port `Depot` : l'ajout automatique d'une
Entreprise cible et son retrait d'un geste, chacun en un commit poussé au Dépôt emploi distant.

Testées en direct (adaptateur factice) et à travers l'API HTTP interne (client HTTP réel).
"""

import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.client import ClientDepot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import AccesAts, EntrepriseCible
from assistant_emploi.depot.port import Depot

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


def _vers_l_app(app) -> httpx.MockTransport:
    api = TestClient(app)

    def servir(requete: httpx.Request) -> httpx.Response:
        reponse = api.request(
            requete.method,
            requete.url.path,
            params=requete.url.params,
            content=requete.content,
            headers=requete.headers,
        )
        return httpx.Response(reponse.status_code, headers=reponse.headers, content=reponse.content)

    return httpx.MockTransport(servir)


@pytest.fixture
def persona(tmp_path) -> Path:
    """Une copie du persona, dont `entreprises_cibles.yaml` porte un commentaire de Théo."""
    copie = shutil.copytree(PERSONA, tmp_path / "persona")
    fichier = copie / "entreprises_cibles.yaml"
    fichier.write_text(
        fichier.read_text(encoding="utf-8").replace(
            "- nom: Atelier Quantique\n", "# Vu au salon.\n- nom: Atelier Quantique\n"
        ),
        encoding="utf-8",
    )
    return copie


@pytest.fixture(params=["factice", "http"])
def depot(request, persona, tmp_path) -> Depot:
    service = depot_factice(persona, tmp_path / "depot")
    if request.param == "factice":
        return service
    return ClientDepot(
        httpx.Client(base_url="http://depot:8000", transport=_vers_l_app(create_app(service)))
    )


@pytest.fixture
def distant(tmp_path) -> Path:
    return tmp_path / "depot" / "distant.git"


def _git(distant: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=distant, check=True, capture_output=True, text=True
    ).stdout


def _dernier_commit(distant: Path) -> tuple[str, list[str]]:
    sortie = _git(distant, "log", "-1", "--format=%s", "--name-only", "main").split("\n")
    return sortie[0], [ligne for ligne in sortie[1:] if ligne]


ORME = EntrepriseCible(
    nom="Orme Conseil",
    acces=AccesAts(ats="greenhouse", slug="ormeconseil"),
    ajout="automatique",
)


def test_l_ajout_d_une_entreprise_cible_est_commite_et_pousse(depot, distant, persona):
    avant = (persona / "entreprises_cibles.yaml").read_text(encoding="utf-8")

    assert depot.ajouter_entreprise_cible(ORME) is True

    assert depot.entreprises_cibles()[-1] == ORME
    message, fichiers = _dernier_commit(distant)
    assert "Orme Conseil" in message
    assert fichiers == ["entreprises_cibles.yaml"]
    ecrit = _git(distant, "show", "main:entreprises_cibles.yaml")
    assert ecrit.startswith(avant)  # les entrées et commentaires de Théo restent tels quels
    assert ecrit.removeprefix(avant) == (
        "- nom: Orme Conseil\n  acces:\n    type: ats\n    ats: greenhouse\n"
        "    slug: ormeconseil\n  ajout: automatique\n"
    )


def test_une_entreprise_deja_cible_au_meme_ats_et_slug_n_est_pas_ajoutee(depot, distant):
    tete = _git(distant, "rev-parse", "main")
    doublon = EntrepriseCible(
        nom="Lumen",
        acces=AccesAts(ats="greenhouse", slug="LumenAnalytics"),
        ajout="automatique",
    )

    assert depot.ajouter_entreprise_cible(doublon) is False

    assert _git(distant, "rev-parse", "main") == tete
    assert [e.nom for e in depot.entreprises_cibles()].count("Lumen") == 0


def test_le_retrait_d_une_entreprise_cible_est_commite_et_garde_les_autres_entrees(
    depot, distant, persona
):
    avant = (persona / "entreprises_cibles.yaml").read_text(encoding="utf-8")

    assert depot.retirer_entreprise_cible("lever", "Atelier-Quantique") is True

    assert "Atelier Quantique" not in [e.nom for e in depot.entreprises_cibles()]
    message, fichiers = _dernier_commit(distant)
    assert "Atelier Quantique" in message
    assert fichiers == ["entreprises_cibles.yaml"]
    ecrit = _git(distant, "show", "main:entreprises_cibles.yaml")
    bloc = (
        "# Vu au salon.\n- nom: Atelier Quantique\n  acces:\n    type: ats\n    ats: lever\n"
        "    slug: atelier-quantique\n    instance: eu\n  ajout: manuel\n"
    )
    assert bloc in avant
    assert ecrit == avant.replace(bloc, "")


def test_retirer_une_entreprise_qui_n_est_pas_cible_ne_commite_rien(depot, distant):
    tete = _git(distant, "rev-parse", "main")

    assert depot.retirer_entreprise_cible("greenhouse", "inconnue") is False

    assert _git(distant, "rev-parse", "main") == tete
