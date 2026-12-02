"""Le port `Depot` sert les fichiers du persona, en direct (adaptateur factice) comme à travers
l'API HTTP interne du service Dépôt (client HTTP réel contre l'app)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.client import ClientDepot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import (
    Profil,
    load_attentes,
    load_entreprises_cibles,
    load_suivi,
)
from assistant_emploi.depot.port import CommitInconnu, Depot, Modifications

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture(params=["factice", "http"])
def depot(request, tmp_path) -> Depot:
    service = depot_factice(PERSONA, tmp_path)
    if request.param == "factice":
        return service
    return ClientDepot(TestClient(create_app(service)))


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


def test_le_depot_sert_les_champs_usuels_du_profil(depot):
    assert depot.profil() == Profil(
        nom="Camille Martin",
        email="camille.martin@example.com",
        telephone="Sur demande",
        linkedin="camille-martin-exemple",
        github="camille-martin-exemple",
        ville="Paris",
    )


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
