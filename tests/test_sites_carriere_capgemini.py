"""L'API de recherche du site carrière de Capgemini (`cg-jobstream-api`) : pages de la liste, texte
complet dès la liste, sur des réponses réelles nettoyées."""

from datetime import UTC, datetime

import pytest
from sites_carriere_support import TransportEnregistre, client_poli, json_enregistre

from assistant_emploi.collecte.ats import Reponse
from assistant_emploi.collecte.ats.port import ErreurAts
from assistant_emploi.collecte.sites_carriere.capgemini import Capgemini

API = "https://cg-jobstream-api.azurewebsites.net/api/job-search"
URL_CONFIG = f"{API}?country_code=fr-fr&search=data"


def _transport(autres: dict | None = None) -> TransportEnregistre:
    return TransportEnregistre(
        {
            ("GET", f"{URL_CONFIG}&page=1"): json_enregistre("capgemini_p1.json"),
            ("GET", f"{URL_CONFIG}&page=2"): json_enregistre("capgemini_p2.json"),
            **(autres or {}),
        }
    )  # l'API n'a pas de robots.txt (404) : tout est permis


def test_le_board_est_le_pays_de_la_recherche():
    board = Capgemini(client_poli(_transport())).board(URL_CONFIG)

    assert board.cle == "capgemini:fr-fr"


def test_la_liste_donne_des_offres_completes_sans_detail_a_demander():
    transport = _transport()
    liste = Capgemini(client_poli(transport)).lister(
        URL_CONFIG, entreprise="Capgemini", connues=lambda _: set()
    )

    assert liste.complete
    assert [o.cle_ats for o in liste.offres] == [
        "capgemini:fr-fr:900101-fr_FR",
        "capgemini:fr-fr:900102-fr_FR",
        "capgemini:fr-fr:900103-en_GB",
    ]
    offre = liste.offres[0].offre
    assert offre.intitule == "Data Scientist confirmé"
    assert offre.entreprise == "Capgemini"
    assert offre.lieu == "Issy-les-Moulineaux, Lyon"
    assert offre.contrat == "cdi"
    assert liste.offres[1].offre.contrat == "stage"
    assert "Concevoir des modèles de prévision" in offre.texte
    assert "<p>" not in offre.texte and "&egrave;" not in offre.texte
    assert offre.url_candidature.startswith("https://careers.capgemini.com/job/")
    # `updated_at` bouge chaque nuit pour toutes les Offres : `indexed_at` date la publication.
    assert offre.premiere_publication_le == datetime(2026, 12, 17, 9, 12, tzinfo=UTC)
    assert liste.offres[0].detail is None
    assert transport.appels() == [f"{URL_CONFIG}&page=1", f"{URL_CONFIG}&page=2"]


def test_le_detail_d_une_offre_listee_est_l_offre_elle_meme():
    capgemini = Capgemini(client_poli(_transport()))
    listee = capgemini.lister(URL_CONFIG, entreprise="Capgemini", connues=lambda _: set()).offres[0]

    assert capgemini.detailler(listee, entreprise="Capgemini") is listee.offre


def test_la_liste_s_arrete_a_la_premiere_page_deja_connue():
    transport = _transport()
    liste = Capgemini(client_poli(transport)).lister(
        URL_CONFIG, entreprise="Capgemini", connues=lambda cles: set(cles)
    )

    assert not liste.complete
    assert transport.appels() == [f"{URL_CONFIG}&page=1"]


def test_la_liste_s_arrete_au_plafond_de_pages():
    liste = Capgemini(client_poli(_transport()), pages_max=1).lister(
        URL_CONFIG, entreprise="Capgemini", connues=lambda _: set()
    )

    assert not liste.complete and len(liste.offres) == 2


def test_une_reponse_qui_n_est_pas_du_json_est_une_erreur():
    transport = _transport(
        {("GET", f"{URL_CONFIG}&page=1"): Reponse(200, None, {"Content-Type": "text/html"}, "<p>")}
    )

    with pytest.raises(ErreurAts):
        Capgemini(client_poli(transport)).lister(
            URL_CONFIG, entreprise="Capgemini", connues=lambda _: set()
        )
