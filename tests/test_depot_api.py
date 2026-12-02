"""Le port `Depot` sert les fichiers du persona, en direct (adaptateur factice) comme à travers
l'API HTTP interne du service Dépôt (client HTTP réel contre l'app)."""

import shutil
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from assistant_emploi.config import Settings
from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.client import ClientDepot, client_depot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import (
    DepotFileError,
    load_attentes,
    load_entreprises_cibles,
    load_suivi,
)
from assistant_emploi.depot.port import CommitInconnu, Depot, Modifications

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture(params=["factice", "http"])
def monter(request, tmp_path):
    """Monte un Dépôt emploi depuis un dossier source, derrière l'adaptateur du paramètre."""

    def _monter(source: Path) -> Depot:
        service = depot_factice(source, tmp_path / "depot")
        if request.param == "factice":
            return service
        return ClientDepot(
            httpx.Client(base_url="http://depot:8000", transport=_vers_l_app(create_app(service)))
        )

    return _monter


@pytest.fixture
def depot(monter) -> Depot:
    return monter(PERSONA)


def _vers_l_app(app) -> httpx.MockTransport:
    """Un transport httpx qui sert les requêtes par l'app ASGI (TestClient), sans réseau."""
    api = TestClient(app)

    def servir(requete: httpx.Request) -> httpx.Response:
        reponse = api.request(requete.method, requete.url.path, params=requete.url.params)
        return httpx.Response(reponse.status_code, headers=reponse.headers, content=reponse.content)

    return httpx.MockTransport(servir)


def test_le_depot_sert_les_attentes(depot):
    assert depot.attentes() == load_attentes(PERSONA / "attentes.yaml")


def test_le_depot_sert_les_entreprises_cibles(depot):
    assert depot.entreprises_cibles() == load_entreprises_cibles(
        PERSONA / "entreprises_cibles.yaml"
    )


def test_le_depot_sert_le_suivi_de_chaque_candidature_par_son_dossier(depot):
    candidatures = PERSONA / "Candidatures"

    assert depot.suivis() == {
        "Atelier-Quantique_2026-11-03": load_suivi(
            candidatures / "Atelier-Quantique_2026-11-03" / "suivi.yaml"
        ),
        "Lumen-Analytics_2026-10-14": load_suivi(
            candidatures / "Lumen-Analytics_2026-10-14" / "suivi.yaml"
        ),
    }


def test_le_depot_sert_les_coordonnees_et_toutes_les_macros_de_profil_tex(depot):
    coordonnees = depot.coordonnees()

    assert (coordonnees.nom, coordonnees.email, coordonnees.ville) == (
        "Camille Martin",
        "camille.martin@example.com",
        "Paris",
    )
    assert coordonnees.macros == {
        "nom": "Camille Martin",
        "email": "camille.martin@example.com",
        "telephone": "Sur demande",
        "linkedin": "camille-martin-exemple",
        "github": "camille-martin-exemple",
        "villeperso": "Paris",
    }


def test_le_depot_sert_les_fiches_projet_avec_leur_texte_entier(depot):
    fiches = depot.fiches_projet()

    assert [(f.id, f.titre) for f in fiches] == [
        ("assistant_recherche_documentaire", "Assistant de recherche documentaire (RAG)"),
        ("detection_anomalies_capteurs", "Détection d'anomalies sur des capteurs industriels"),
    ]
    assert fiches[1].texte == (PERSONA / "projets" / "detection_anomalies_capteurs.md").read_text(
        encoding="utf-8"
    )


def test_le_depot_donne_les_fichiers_modifies_depuis_un_commit(depot):
    tout = depot.modifications_depuis(None)

    depuis_la_tete = depot.modifications_depuis(tout.tete)

    assert "Candidatures/Lumen-Analytics_2026-10-14/suivi.yaml" in tout.chemins
    assert depuis_la_tete == Modifications(tete=tout.tete, chemins=[])


def test_un_commit_inconnu_du_depot_est_signale_pour_tout_reconstruire(depot):
    with pytest.raises(CommitInconnu):
        depot.modifications_depuis("0" * 40)


@pytest.mark.parametrize("depuis", ["--output=/tmp/x", "HEAD~1", "abc", "g" * 40, "a" * 41])
def test_l_api_refuse_un_depuis_qui_n_est_pas_un_sha(depuis, tmp_path):
    api = TestClient(create_app(depot_factice(PERSONA, tmp_path)))

    assert api.get("/modifications", params={"depuis": depuis}).status_code == 400


def test_le_client_du_depot_vise_l_url_et_le_delai_des_reglages(tmp_path):
    vues = []
    app = _vers_l_app(create_app(depot_factice(PERSONA, tmp_path)))

    def observer(requete: httpx.Request) -> httpx.Response:
        vues.append(requete)
        return app.handle_request(requete)

    reglages = Settings(depot_api_url="http://depot.test:8123", depot_timeout_api=7)
    client = client_depot(reglages, transport=httpx.MockTransport(observer))

    assert client.attentes() == load_attentes(PERSONA / "attentes.yaml")
    assert str(vues[0].url) == "http://depot.test:8123/attentes"
    assert vues[0].extensions["timeout"]["read"] == 7


def test_un_fichier_invalide_du_depot_est_signale_par_son_chemin_relatif(monter, tmp_path):
    persona = shutil.copytree(PERSONA, tmp_path / "persona")
    (persona / "attentes.yaml").write_text("poids: [\n", encoding="utf-8")
    depot = monter(persona)

    with pytest.raises(DepotFileError) as erreur:
        depot.attentes()

    assert erreur.value.chemin == Path("attentes.yaml")


def test_l_api_repond_500_a_un_fichier_invalide_sans_chemin_absolu(tmp_path):
    persona = shutil.copytree(PERSONA, tmp_path / "persona")
    (persona / "attentes.yaml").write_text("poids: [\n", encoding="utf-8")
    api = TestClient(create_app(depot_factice(persona, tmp_path / "depot")))

    reponse = api.get("/attentes")

    assert reponse.status_code == 500
    assert reponse.json()["chemin"] == "attentes.yaml"
    assert str(tmp_path) not in reponse.text
