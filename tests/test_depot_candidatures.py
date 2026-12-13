"""Les écritures de suivi du port `Depot` : créer une Candidature, ajouter un événement, appliquer
une transition. Chacune fait un commit poussé au Dépôt emploi distant.

Testées en direct (adaptateur factice) et à travers l'API HTTP interne (client HTTP réel).
"""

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
from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie
from assistant_emploi.depot.port import (
    CandidatureInconnue,
    Depot,
    EcritureRefusee,
    EcrituresBloquees,
    NouvelleCandidature,
    Transition,
)

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
JOUR = dt.date(2026, 12, 3)


def _vers_l_app(app) -> httpx.MockTransport:
    """Un transport httpx qui sert les requêtes par l'app ASGI (TestClient), sans réseau."""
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


@pytest.fixture(params=["factice", "http"])
def depot(request, tmp_path) -> Depot:
    service = depot_factice(PERSONA, tmp_path / "depot")
    if request.param == "factice":
        return service
    return ClientDepot(
        httpx.Client(base_url="http://depot:8000", transport=_vers_l_app(create_app(service)))
    )


@pytest.fixture
def distant(tmp_path) -> Path:
    return tmp_path / "depot" / "distant.git"


def _dernier_commit(distant: Path) -> tuple[str, list[str]]:
    """Le message et les fichiers du dernier commit de `main` sur le distant."""
    sortie = subprocess.run(
        ["git", "log", "-1", "--format=%s", "--name-only", "main"],
        cwd=distant,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\n")
    return sortie[0], [ligne for ligne in sortie[1:] if ligne]


def _nouvelle(entreprise: str = "Pixelia", **champs) -> NouvelleCandidature:
    return NouvelleCandidature(
        offre=OffreSuivie(
            intitule="Ingénieur Machine Learning",
            entreprise=entreprise,
            url="https://jobs.lever.co/pixelia/0000-ingenieur-ml",
            source="Welcome to the Jungle",
        ),
        date=JOUR,
        **champs,
    )


def test_creer_une_candidature_ecrit_son_suivi_en_preparation_et_le_pousse(depot, distant):
    dossier = depot.creer_candidature(_nouvelle())

    assert dossier == "Pixelia_2026-12-03"
    suivi = depot.suivi(dossier)
    assert suivi.etat == "en_preparation"
    assert suivi.offre.entreprise == "Pixelia"
    assert [(e.date, e.type, e.vers) for e in suivi.evenements] == [
        (JOUR, "changement_etat", "en_preparation")
    ]
    assert dossier in depot.suivis()
    message, fichiers = _dernier_commit(distant)
    assert "Pixelia" in message
    assert fichiers == ["Candidatures/Pixelia_2026-12-03/suivi.yaml"]


def test_une_candidature_sans_entreprise_connue_a_un_dossier_et_un_commit_lisibles(depot, distant):
    dossier = depot.creer_candidature(_nouvelle(entreprise=""))

    assert dossier == "Entreprise-inconnue_2026-12-03"
    assert depot.suivi(dossier).offre.entreprise == ""
    message, _ = _dernier_commit(distant)
    assert message == "Candidature : création (entreprise inconnue)"


def test_deux_candidatures_chez_la_meme_entreprise_le_meme_jour_ont_des_dossiers_distincts(depot):
    premiere = depot.creer_candidature(_nouvelle())
    seconde = depot.creer_candidature(_nouvelle(note="Seconde Offre, même jour."))

    assert (premiere, seconde) == ("Pixelia_2026-12-03", "Pixelia_2026-12-03_2")
    assert depot.suivi(seconde).evenements[0].note == "Seconde Offre, même jour."
    assert depot.suivi(premiere).evenements[0].note is None


def test_le_dossier_d_une_entreprise_au_nom_compose_suit_celui_des_candidatures_passees(depot):
    nouvelle = _nouvelle("Atelier Quantique").model_copy(update={"date": dt.date(2026, 11, 3)})

    dossier = depot.creer_candidature(nouvelle)

    # « Atelier-Quantique_2026-11-03 » existe déjà dans le Dépôt du persona.
    assert dossier == "Atelier-Quantique_2026-11-03_2"
    assert depot.suivi("Atelier-Quantique_2026-11-03").etat == "prete"


@pytest.mark.parametrize("dossier", ["Inconnue_2026-12-03", "..", "../Candidatures/x", "."])
def test_un_dossier_de_candidature_inconnu_ou_hors_des_candidatures_est_refuse(depot, dossier):
    with pytest.raises(CandidatureInconnue):
        depot.suivi(dossier)


LUMEN = "Lumen-Analytics_2026-10-14"


def test_un_evenement_date_s_ajoute_au_journal_sans_changer_l_etat(depot, distant):
    avant = depot.suivi(LUMEN)
    relance = Evenement(date=dt.date(2026, 12, 1), type="relance", note="Relance par email.")

    depot.ajouter_evenement(LUMEN, relance)

    apres = depot.suivi(LUMEN)
    assert apres.etat == avant.etat == "envoyee"
    assert apres.evenements == [*avant.evenements, relance]
    message, fichiers = _dernier_commit(distant)
    assert "relance" in message
    assert fichiers == [f"Candidatures/{LUMEN}/suivi.yaml"]


def test_un_evenement_sur_une_candidature_inconnue_est_refuse(depot):
    with pytest.raises(CandidatureInconnue):
        depot.ajouter_evenement("Inconnue_2026-12-03", Evenement(date=JOUR, type="note"))


def test_un_changement_d_etat_ne_passe_pas_par_le_journal_des_evenements(depot):
    changement = Evenement(date=JOUR, type="changement_etat", vers="refusee")

    with pytest.raises(EcritureRefusee, match="transition"):
        depot.ajouter_evenement(LUMEN, changement)

    assert depot.suivi(LUMEN).etat == "envoyee"


ATELIER = "Atelier-Quantique_2026-11-03"


def test_l_envoi_fait_passer_une_candidature_prete_a_envoyee_avec_sa_date_et_sa_source(
    depot, distant
):
    envoi = Envoi(date=JOUR, source="Lever")

    depot.appliquer_transition(ATELIER, Transition(vers="envoyee", date=JOUR, envoi=envoi))

    suivi = depot.suivi(ATELIER)
    assert (suivi.etat, suivi.envoi) == ("envoyee", envoi)
    assert (suivi.evenements[-1].type, suivi.evenements[-1].vers) == ("changement_etat", "envoyee")
    message, fichiers = _dernier_commit(distant)
    assert "envoyee" in message
    assert fichiers == [f"Candidatures/{ATELIER}/suivi.yaml"]


def _tete(distant: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "main"], cwd=distant, check=True, capture_output=True, text=True
    ).stdout


def test_une_transition_refusee_par_la_machine_a_etats_ne_change_rien(depot, distant):
    tete = _tete(distant)

    with pytest.raises(EcritureRefusee, match="« envoyee ».*« acceptee »"):
        depot.appliquer_transition(LUMEN, Transition(vers="acceptee", date=JOUR))

    assert depot.suivi(LUMEN).etat == "envoyee"
    assert _tete(distant) == tete


def test_l_envoi_sans_sa_date_ni_sa_source_est_refuse(depot):
    with pytest.raises(EcritureRefusee, match="Envoi"):
        depot.appliquer_transition(ATELIER, Transition(vers="envoyee", date=JOUR))

    assert depot.suivi(ATELIER).etat == "prete"


def test_la_reouverture_d_une_candidature_sans_reponse_garde_son_envoi(depot):
    depot.appliquer_transition(LUMEN, Transition(vers="sans_reponse", date=JOUR))

    depot.appliquer_transition(LUMEN, Transition(vers="en_entretien", date=JOUR, note="Tardif."))

    suivi = depot.suivi(LUMEN)
    assert suivi.etat == "en_entretien"
    assert suivi.envoi.date == dt.date(2026, 10, 14)
    assert [e.vers for e in suivi.evenements if e.type == "changement_etat"] == [
        "sans_reponse",
        "en_entretien",
    ]


def _fichier_du_distant(distant: Path, chemin: str) -> str:
    return subprocess.run(
        ["git", "show", f"main:{chemin}"], cwd=distant, check=True, capture_output=True, text=True
    ).stdout


def test_les_commentaires_de_theo_dans_suivi_yaml_survivent_aux_ecritures(tmp_path):
    persona = shutil.copytree(PERSONA, tmp_path / "persona")
    suivi = persona / "Candidatures" / LUMEN / "suivi.yaml"
    texte = suivi.read_text(encoding="utf-8")
    texte = texte.replace("evenements:\n", "# Relancer après le salon.\nevenements:\n")
    texte = texte.replace("type: accuse_reception", "type: accuse_reception  # par email")
    suivi.write_text(texte, encoding="utf-8")
    depot = depot_factice(persona, tmp_path / "depot")

    depot.ajouter_evenement(LUMEN, Evenement(date=dt.date(2026, 12, 1), type="relance"))
    depot.appliquer_transition(LUMEN, Transition(vers="refusee", date=dt.date(2026, 12, 2)))

    ecrit = _fichier_du_distant(
        tmp_path / "depot" / "distant.git", f"Candidatures/{LUMEN}/suivi.yaml"
    )
    assert ecrit.startswith("etat: refusee\n")
    assert ecrit.replace("etat: refusee", "etat: envoyee").startswith(texte)
    assert ecrit.endswith(
        "  - date: 2026-12-01\n    type: relance\n"
        "  - date: 2026-12-02\n    type: changement_etat\n    vers: refusee\n"
    )


def test_une_candidature_inconnue_est_nommee_par_son_dossier(depot):
    with pytest.raises(CandidatureInconnue) as erreur:
        depot.ajouter_evenement("Inconnue_2026-12-03", Evenement(date=JOUR, type="note"))

    assert str(erreur.value) == "Inconnue_2026-12-03"


def test_des_ecritures_bloquees_par_un_conflit_le_restent_a_travers_l_api(tmp_path, monkeypatch):
    service = depot_factice(PERSONA, tmp_path / "depot")
    client = ClientDepot(
        httpx.Client(base_url="http://depot:8000", transport=_vers_l_app(create_app(service)))
    )

    def bloquee(*_):
        raise EcrituresBloquees("assistant/conflit-abc1234")

    monkeypatch.setattr(service, "ecrire", bloquee)

    with pytest.raises(EcrituresBloquees, match="assistant/conflit-abc1234"):
        client.creer_candidature(_nouvelle())
