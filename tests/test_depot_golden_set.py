"""Le golden set du Dépôt emploi par le port `Depot` : lu, écrit par le service Dépôt (un commit
poussé), et les `annonce.md` des Candidatures. En direct (adaptateur factice) comme à travers
l'API HTTP interne (client HTTP réel)."""

import datetime as dt
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.client import ClientDepot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Label, OffreLabellisee, load_golden_set
from assistant_emploi.depot.port import Depot, EcritureRefusee

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"


@pytest.fixture(params=["factice", "http"])
def monter(request, tmp_path):
    """Le port `Depot` du persona, derrière l'adaptateur du paramètre ; renvoie aussi le clone
    du service."""

    def _monter(source: Path = PERSONA) -> tuple[Depot, Path]:
        service = depot_factice(source, tmp_path / "depot")
        clone = tmp_path / "depot" / "clone"
        if request.param == "factice":
            return service, clone
        api = TestClient(create_app(service))

        def servir(requete: httpx.Request) -> httpx.Response:
            reponse = api.request(
                requete.method,
                requete.url.path,
                params=requete.url.params,
                content=requete.content,
                headers=requete.headers,
            )
            return httpx.Response(
                reponse.status_code, headers=reponse.headers, content=reponse.content
            )

        client = ClientDepot(
            httpx.Client(base_url="http://depot:8000", transport=httpx.MockTransport(servir))
        )
        return client, clone

    return _monter


def _offre(identifiant: str = "99_nouvelle", **label) -> OffreLabellisee:
    return OffreLabellisee(
        id=identifiant,
        intitule="Ingénieur ML",
        entreprise="Brumeval",
        lieu="Paris 9e",
        source="LinkedIn",
        url="https://example.com/brumeval/ml",
        label=Label(**{"valeur": "go", "donne_le": dt.date(2026, 12, 5), **label}),
        pieges=["fourchette_experience"],
        texte="CDI, hybride. Python, PyTorch.\n",
    )


def test_le_golden_set_du_persona_est_lu_par_le_port(monter):
    depot, _ = monter()

    identifiants = [offre.id for offre in depot.golden_set().offres]

    assert identifiants == [o.id for o in load_golden_set(PERSONA / "evaluation" / "golden_set")]


def test_une_offre_labellisee_ecrite_est_relue_avec_le_schema_du_persona(monter):
    depot, clone = monter()
    offre = _offre()

    depot.ecrire_offre_labellisee(offre)

    assert offre in depot.golden_set().offres
    assert offre in load_golden_set(clone / "evaluation" / "golden_set")


def test_une_offre_relabellisee_remplace_son_fichier(monter):
    depot, _ = monter()
    depot.ecrire_offre_labellisee(_offre())

    depot.ecrire_offre_labellisee(_offre(valeur="no-go", motif="lieu"))

    [relue] = [o for o in depot.golden_set().offres if o.id == "99_nouvelle"]
    assert (relue.label.valeur, relue.label.motif) == ("no-go", "lieu")


def test_l_ecriture_est_un_commit_pousse_au_depot_distant(monter, tmp_path):
    depot, _ = monter()

    depot.ecrire_offre_labellisee(_offre())

    sujet = subprocess.run(
        ["git", "--git-dir", str(tmp_path / "depot" / "distant.git"), "log", "-1", "--format=%s"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert sujet == "Golden set : 99_nouvelle"


def test_un_golden_set_absent_est_vide(monter, tmp_path):
    vide = tmp_path / "source"
    vide.mkdir()
    (vide / "attentes.yaml").write_text("", encoding="utf-8")
    depot, _ = monter(vide)

    assert depot.golden_set().offres == []
    assert depot.golden_set().illisibles == []


@pytest.mark.parametrize("identifiant", ["../evasion", "a/b", "", ".", "avec espace"])
def test_un_identifiant_qui_sortirait_du_golden_set_est_refuse(monter, identifiant):
    depot, _ = monter()

    with pytest.raises(EcritureRefusee):
        depot.ecrire_offre_labellisee(_offre(identifiant))


def test_le_port_sert_l_annonce_de_chaque_candidature_par_son_dossier(monter):
    depot, _ = monter()

    annonces = depot.annonces()

    assert set(annonces) == {"Atelier-Quantique_2026-11-03", "Lumen-Analytics_2026-10-14"}
    assert annonces["Lumen-Analytics_2026-10-14"] == (
        PERSONA / "Candidatures" / "Lumen-Analytics_2026-10-14" / "annonce.md"
    ).read_text(encoding="utf-8")


def test_un_fichier_mal_edite_est_ignore_et_signale_sans_cacher_les_autres(monter, tmp_path):
    source = tmp_path / "source"
    shutil.copytree(PERSONA, source)
    (source / "evaluation" / "golden_set" / "99_cassee.md").write_text(
        "---\nintitule: Sans label\n---\nTexte.\n", encoding="utf-8"
    )
    depot, _ = monter(source)

    golden = depot.golden_set()

    assert golden.illisibles == ["99_cassee"]
    assert [o.id for o in golden.offres] == [
        o.id for o in load_golden_set(PERSONA / "evaluation" / "golden_set")
    ]


def test_marquer_les_pieges_reecrit_le_frontmatter_sans_toucher_au_label(monter):
    depot, clone = monter()
    [avant] = [o for o in depot.golden_set().offres if o.id == "09_regie_data_sans_client"]

    depot.marquer_pieges("09_regie_data_sans_client", ["senior_sans_chiffre", "esn_client_final"])

    [relue] = [
        o
        for o in load_golden_set(clone / "evaluation" / "golden_set")
        if o.id == "09_regie_data_sans_client"
    ]
    assert relue.pieges == ["esn_client_final", "senior_sans_chiffre"]
    assert relue.model_copy(update={"pieges": []}) == avant
    sujet = subprocess.run(
        ["git", "-C", str(clone), "log", "-1", "--format=%s"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert sujet == "Golden set : pièges de 09_regie_data_sans_client"


def test_retirer_le_dernier_piege_efface_la_cle_du_frontmatter(monter):
    depot, clone = monter()

    depot.marquer_pieges("03_vectorielle_ingenieur_ia_3_5_ans", [])

    fichier = clone / "evaluation" / "golden_set" / "03_vectorielle_ingenieur_ia_3_5_ans.md"
    assert "pieges" not in fichier.read_text(encoding="utf-8")
    [relue] = [o for o in depot.golden_set().offres if o.id == fichier.stem]
    assert relue.pieges == []
    assert relue.label.valeur == "go"


@pytest.mark.parametrize("identifiant", ["99_absente", "../evasion"])
def test_marquer_les_pieges_d_une_offre_absente_du_golden_set_est_refuse(monter, identifiant):
    depot, _ = monter()

    with pytest.raises(EcritureRefusee):
        depot.marquer_pieges(identifiant, ["fourchette_experience"])
