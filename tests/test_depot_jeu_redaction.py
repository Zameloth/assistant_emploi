"""Le jeu de l'évaluation de la rédaction (#70) lu par le port `Depot` : Lettres piégées de
`evaluation/redaction/pieges/`, lettres saines (les lettres validées), Fiches projet et
`CLAUDE.md`. En direct (adaptateur factice) comme à travers l'API HTTP interne."""

import shutil
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.client import ClientDepot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.port import Depot

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture(params=["factice", "http"])
def monter(request, tmp_path):
    def _monter(source: Path = PERSONA) -> Depot:
        service = depot_factice(source, tmp_path / "depot")
        if request.param == "factice":
            return service
        api = TestClient(create_app(service))

        def servir(requete: httpx.Request) -> httpx.Response:
            reponse = api.request(
                requete.method, requete.url.path, params=requete.url.params, content=requete.content
            )
            return httpx.Response(
                reponse.status_code, headers=reponse.headers, content=reponse.content
            )

        return ClientDepot(
            httpx.Client(base_url="http://depot:8000", transport=httpx.MockTransport(servir))
        )

    return _monter


def test_le_jeu_du_persona_porte_ses_lettres_piegees_et_sa_lettre_saine(monter):
    jeu = monter().jeu_redaction()

    assert sorted(p.id for p in jeu.pieges) == sorted(
        p.stem for p in (PERSONA / "evaluation" / "redaction" / "pieges").glob("*.yaml")
    )
    chiffre = next(p for p in jeu.pieges if p.id == "chiffre_gonfle")
    assert chiffre.categorie == "chiffre_gonfle"
    assert chiffre.source == "lettre_motivation/lettre_lumen_analytics.tex"
    assert chiffre.indices == ["0,93"]
    assert (chiffre.statut, chiffre.emplacement) == ("non_etayee", "lettre/valeur")
    assert "0,61 à 0,93" in chiffre.lettre
    assert [lettre.chemin for lettre in jeu.lettres_saines] == [
        "lettre_motivation/lettre_lumen_analytics.tex"
    ]
    assert jeu.illisibles == []


def test_les_fiches_du_jeu_comprennent_les_fiches_supplementaires_de_l_evaluation(monter):
    """La fiche dont la mise en garde est sous `## Attention` reste hors de `projets/` (elle ne
    change pas le contexte de la rédaction) : le jeu l'ajoute après les Fiches projet."""
    jeu = monter().jeu_redaction()

    assert [f.id for f in jeu.fiches_projet] == [
        "assistant_recherche_documentaire",
        "detection_anomalies_capteurs",
        "tableau_de_bord_qualite_air",
    ]
    assert "Kubernetes" in jeu.claude_md


def test_un_piege_illisible_est_ignore_et_signale(monter, tmp_path):
    source = tmp_path / "persona"
    shutil.copytree(PERSONA, source)
    pieges = source / "evaluation" / "redaction" / "pieges"
    (pieges / "casse.yaml").write_text("categorie: inconnue\n")
    sans_indice = (pieges / "chiffre_gonfle.yaml").read_text().replace('["0,93"]', "[]")
    (pieges / "sans_indice.yaml").write_text(sans_indice)
    hors_piege = (pieges / "chiffre_gonfle.yaml").read_text().replace('["0,93"]', '["0,99"]')
    (pieges / "indice_hors_piege.yaml").write_text(hors_piege)

    jeu = monter(source).jeu_redaction()

    assert jeu.illisibles == ["casse", "indice_hors_piege", "sans_indice"]
    assert len(jeu.pieges) == 6


def test_sans_dossier_d_evaluation_le_jeu_est_vide(monter, tmp_path):
    source = tmp_path / "persona"
    shutil.copytree(PERSONA, source)
    shutil.rmtree(source / "evaluation" / "redaction")

    jeu = monter(source).jeu_redaction()

    assert jeu.pieges == []
    assert [f.id for f in jeu.fiches_projet] == [
        "assistant_recherche_documentaire",
        "detection_anomalies_capteurs",
    ]
