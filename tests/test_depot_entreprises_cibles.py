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
    """Une copie du persona, dont `entreprises_cibles.yaml` porte un commentaire de
    l'utilisateur."""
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
    # Les entrées et commentaires de l'utilisateur restent tels quels.
    assert ecrit.startswith(avant)
    assert ecrit.removeprefix(avant) == (
        '- nom: "Orme Conseil"\n  acces:\n    type: ats\n    ats: greenhouse\n'
        '    slug: "ormeconseil"\n  ajout: automatique\n'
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
    bloc = (  # le commentaire au-dessus reste : il peut annoncer une section du fichier
        "- nom: Atelier Quantique\n  acces:\n    type: ats\n    ats: lever\n"
        "    slug: atelier-quantique\n    instance: eu\n  ajout: manuel\n"
    )
    assert bloc in avant
    assert ecrit == avant.replace(bloc, "")


def test_retirer_une_entreprise_qui_n_est_pas_cible_ne_commite_rien(depot, distant):
    tete = _git(distant, "rev-parse", "main")

    assert depot.retirer_entreprise_cible("greenhouse", "inconnue") is False

    assert _git(distant, "rev-parse", "main") == tete


FIN_COMMENTEE = """\
# Entreprises cibles fictives.

- nom: "Lumen Analytics"
  acces:
    type: ats
    ats: greenhouse
    slug: "lumenanalytics"
  ajout: manuel

# À regarder plus tard :
# - Orme Conseil, quand elle recrutera.
#   (voir le salon de mars)
"""


def test_un_ajout_puis_son_retrait_rendent_le_fichier_a_l_identique(tmp_path):
    persona = shutil.copytree(PERSONA, tmp_path / "persona")
    (persona / "entreprises_cibles.yaml").write_text(FIN_COMMENTEE, encoding="utf-8")
    depot = depot_factice(persona, tmp_path / "depot")
    distant = tmp_path / "depot" / "distant.git"

    depot.ajouter_entreprise_cible(ORME)
    ajoute = _git(distant, "show", "main:entreprises_cibles.yaml")
    depot.retirer_entreprise_cible("greenhouse", "ormeconseil")

    assert ajoute.endswith(
        "  ajout: automatique\n\n# À regarder plus tard :\n"
        "# - Orme Conseil, quand elle recrutera.\n#   (voir le salon de mars)\n"
    )
    assert _git(distant, "show", "main:entreprises_cibles.yaml") == FIN_COMMENTEE


def test_une_entreprise_deja_cible_est_reconnue_sans_toucher_au_distant(tmp_path):
    service = depot_factice(PERSONA, tmp_path / "depot")
    (tmp_path / "depot" / "distant.git").rename(tmp_path / "injoignable.git")
    deja = EntrepriseCible(
        nom="Lumen Analytics",
        acces=AccesAts(ats="greenhouse", slug="lumenanalytics"),
        ajout="automatique",
    )

    assert service.ajouter_entreprise_cible(deja) is False  # ni fetch, ni rebase, ni push


def test_les_alias_d_une_entreprise_cible_sont_lus(depot):
    avec_alias = EntrepriseCible(
        nom="Orme Conseil",
        acces=AccesAts(ats="greenhouse", slug="ormeconseil"),
        ajout="manuel",
        alias=["Orme", "OC Conseil"],
    )

    assert depot.ajouter_entreprise_cible(avec_alias) is True

    assert depot.entreprises_cibles()[-1].alias == ["Orme", "OC Conseil"]


def test_une_entreprise_cible_sans_alias_n_en_a_aucun(depot):
    assert all(e.alias == [] for e in depot.entreprises_cibles())
