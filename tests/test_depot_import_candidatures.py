"""Le port `Depot` pour l'import des Candidatures passées (#48) : ce qu'il lit de `Candidatures/`
(inventaire, dossiers, date de leur premier commit) et l'import en lot, en un seul commit.

Le Dépôt emploi est le persona, augmenté de dossiers de Candidatures passées fictifs commités à
des dates choisies. Testé en direct (service Dépôt) et à travers l'API HTTP interne.
"""

import datetime as dt
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from historique_support import depot_historique, git

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.client import ClientDepot
from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie, SuiviCandidature
from assistant_emploi.depot.port import (
    CandidatureImportee,
    CandidatureInconnue,
    Depot,
    DossierExistant,
    EcritureRefusee,
)
from assistant_emploi.depot.service import ServiceDepot

INVENTAIRE = """# Inventaire des Candidatures

| Entreprise | Date | annonce.md | Lettre | Variante CV | Statut |
|---|---|---|---|---|---|
| Brumeval | 2026-06-02 | oui | lettre.txt | cv_fr_data.tex | refus |
| Cobaltix | inconnue | non | non | non | sans réponse |
"""


HISTORIQUE = [
    (dt.date(2026, 6, 2), {"Candidatures/Brumeval_2026-06-02/annonce.md": "# Analyste\n"}),
    (
        dt.date(2026, 6, 20),
        {
            "Candidatures/Cobaltix/lettre.txt": "Madame, Monsieur,\n",
            "Candidatures/INVENTAIRE.md": INVENTAIRE,
            "Candidatures/notes.md": "Un fichier à la racine, ignoré.\n",
        },
    ),
    (dt.date(2026, 7, 1), {"Candidatures/Brumeval_2026-06-02/cv.pdf": "%PDF"}),
]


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
def service(tmp_path) -> ServiceDepot:
    return ServiceDepot.ouvrir(tmp_path / "clone", depot_historique(tmp_path, HISTORIQUE))


@pytest.fixture(params=["service", "http"])
def depot(request, service) -> Depot:
    if request.param == "service":
        return service
    return ClientDepot(
        httpx.Client(base_url="http://depot:8000", transport=_vers_l_app(create_app(service)))
    )


def test_le_depot_donne_l_inventaire_et_chaque_dossier_avec_la_date_de_son_premier_commit(depot):
    passees = depot.candidatures_passees()

    assert passees.inventaire == INVENTAIRE
    assert passees.dossiers == [
        DossierExistant(
            nom="Atelier-Quantique_2026-11-03", premier_commit=dt.date(2026, 1, 5), suivi=True
        ),
        DossierExistant(nom="Brumeval_2026-06-02", premier_commit=dt.date(2026, 6, 2)),
        DossierExistant(nom="Cobaltix", premier_commit=dt.date(2026, 6, 20)),
        DossierExistant(
            nom="Lumen-Analytics_2026-10-14", premier_commit=dt.date(2026, 1, 5), suivi=True
        ),
    ]


def _suivi(entreprise: str, jour: dt.date) -> SuiviCandidature:
    return SuiviCandidature(
        etat="envoyee",
        offre=OffreSuivie(intitule="Analyste", entreprise=entreprise, source="inconnue"),
        drapeaux=["importee"],
        envoi=Envoi(date=jour, source="inconnue"),
        evenements=[
            Evenement(date=jour, type="changement_etat", vers="envoyee"),
            Evenement(date=jour, type="envoi"),
        ],
    )


def _commits(distant: Path) -> list[str]:
    return git(distant, "log", "--format=%s", "main").splitlines()


def _fichiers_du_dernier_commit(distant: Path) -> set[str]:
    sortie = git(distant, "show", "--format=", "--name-status", "--no-renames", "main")
    return {tuple(ligne.split("\t")) for ligne in sortie.splitlines() if ligne}


def test_l_import_ecrit_les_suivis_et_renomme_en_un_seul_commit_pousse(depot, tmp_path):
    distant = tmp_path / "distant.git"
    avant = len(_commits(distant))
    brumeval, cobaltix = (
        _suivi("Brumeval", dt.date(2026, 6, 2)),
        _suivi("Cobaltix", dt.date(2026, 6, 20)),
    )

    depot.importer_candidatures(
        [
            CandidatureImportee(dossier="Brumeval_2026-06-02", suivi=brumeval),
            CandidatureImportee(
                dossier="Cobaltix", renommer_en="Cobaltix_2026-06-20", suivi=cobaltix
            ),
        ]
    )

    assert len(_commits(distant)) == avant + 1
    assert _commits(distant)[0] == "Import des Candidatures passées (2)"
    assert _fichiers_du_dernier_commit(distant) == {
        ("A", "Candidatures/Brumeval_2026-06-02/suivi.yaml"),
        ("D", "Candidatures/Cobaltix/lettre.txt"),
        ("A", "Candidatures/Cobaltix_2026-06-20/lettre.txt"),
        ("A", "Candidatures/Cobaltix_2026-06-20/suivi.yaml"),
    }
    assert depot.suivis()["Brumeval_2026-06-02"] == brumeval
    assert depot.suivis()["Cobaltix_2026-06-20"] == cobaltix


@pytest.mark.parametrize(
    ("importee", "refus"),
    [
        (
            CandidatureImportee(
                dossier="Lumen-Analytics_2026-10-14",
                suivi=_suivi("Lumen Analytics", dt.date(2026, 10, 14)),
            ),
            EcritureRefusee,
        ),
        (
            CandidatureImportee(
                dossier="Cobaltix",
                renommer_en="Brumeval_2026-06-02",
                suivi=_suivi("Cobaltix", dt.date(2026, 6, 20)),
            ),
            EcritureRefusee,
        ),
        (
            CandidatureImportee(dossier="Ferrolis", suivi=_suivi("Ferrolis", dt.date(2026, 6, 20))),
            CandidatureInconnue,
        ),
        (
            CandidatureImportee(
                dossier="Brumeval_2026-06-02", suivi=_suivi("Brumeval", dt.date(2026, 6, 2))
            ),
            EcritureRefusee,
        ),
    ],
    ids=["deja-suivi", "nom-vise-existant", "dossier-inconnu", "doublon"],
)
def test_un_import_refuse_n_ecrit_rien_pas_meme_les_autres_candidatures(
    depot, tmp_path, importee, refus
):
    distant = tmp_path / "distant.git"
    avant = _commits(distant)
    premiere = CandidatureImportee(
        dossier="Brumeval_2026-06-02", suivi=_suivi("Brumeval", dt.date(2026, 6, 2))
    )

    with pytest.raises(refus):
        depot.importer_candidatures([premiere, importee])

    assert _commits(distant) == avant
    assert "Brumeval_2026-06-02" not in depot.suivis()
    assert "Cobaltix" in {d.nom for d in depot.candidatures_passees().dossiers}
