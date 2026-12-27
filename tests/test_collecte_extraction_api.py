"""L'extraction d'une Offre depuis un texte ou une page inconnue, au seam des API qui
enregistrent une Offre : `POST /offres` et `POST /candidatures` (extracteur et pages simulés)."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from extraction_simulee import ExtracteurSimule, PagesSimulees
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_collecte_extraction import TEXTE_OFFRE

from assistant_emploi.collecte.ats import ClientEnregistre, Lever, Reponse, SmartRecruiters
from assistant_emploi.collecte.extraction import (
    ExtracteurLLM,
    ExtractionEchouee,
    ExtractionIndisponible,
    IndicesPage,
    OffreExtraite,
)
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.page import Page, PageInaccessible
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS, HorlogeReglable

PERSONA = Path(__file__).parent / "fixtures" / "persona"
URL = "https://carrieres.brasserie-numerique.example/offres/ingenieur-data"


COMPLETE = OffreExtraite(
    entreprise="Brasserie Numérique",
    titre="Ingénieur data",
    ville="Lyon",
    contrat="cdi",
    teletravail="hybride",
    texte="Le texte de l'Offre, nettoyé.",
)


@pytest.fixture
def monter(engine, client_web, tmp_path):
    def _monter(extracteur, pages=None, registre_ats=None):
        client = client_web(
            job_queue=App(connector=InMemoryConnector()),
            extracteur=extracteur,
            pages=pages or PagesSimulees(),
            registre_ats=registre_ats or {},
            depot=depot_factice(PERSONA, tmp_path / "depot"),
            horloge=HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS)),
        )

        def session_de_test():
            with Session(engine) as session:
                yield session

        client.app.dependency_overrides[get_session] = session_de_test
        return client

    return _monter


def test_un_texte_colle_sans_aucun_champ_cree_une_offre_aux_champs_extraits(monter, engine):
    extracteur = ExtracteurSimule(COMPLETE)

    reponse = monter(extracteur).post("/api/offres", json={"texte": TEXTE_OFFRE})

    assert reponse.status_code == 201
    assert extracteur.textes == [TEXTE_OFFRE]
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Brasserie Numérique",
            "Ingénieur data",
            "Lyon",
        )
        assert session.scalars(select(Apparition)).one().texte == TEXTE_OFFRE


def test_un_texte_colle_garde_le_contrat_et_le_teletravail_extraits(monter, engine):
    reponse = monter(ExtracteurSimule(COMPLETE)).post("/api/offres", json={"texte": TEXTE_OFFRE})

    assert reponse.status_code == 201
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.contrat, offre.teletravail) == ("cdi", "hybride")


def test_un_champ_saisi_n_est_jamais_ecrase_par_l_extraction(monter, engine):
    reponse = monter(ExtracteurSimule(COMPLETE)).post(
        "/api/offres", json={"texte": TEXTE_OFFRE, "entreprise": "Brasserie SAS", "ville": "Nantes"}
    )

    assert reponse.status_code == 201
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Brasserie SAS",
            "Ingénieur data",
            "Nantes",
        )


def test_l_extraction_n_est_pas_appelee_quand_l_entreprise_le_titre_et_la_ville_sont_saisis(monter):
    extracteur = ExtracteurSimule(COMPLETE)

    reponse = monter(extracteur).post(
        "/api/offres",
        json={
            "texte": TEXTE_OFFRE,
            "entreprise": "Acme",
            "titre": "Data Engineer",
            "ville": "Lille",
        },
    )

    assert reponse.status_code == 201
    assert extracteur.textes == []


def test_une_ville_manquante_suffit_a_declencher_l_extraction(monter, engine):
    extracteur = ExtracteurSimule(COMPLETE)

    reponse = monter(extracteur).post(
        "/api/offres",
        json={"texte": TEXTE_OFFRE, "entreprise": "Acme", "titre": "Data Engineer"},
    )

    assert reponse.status_code == 201
    assert extracteur.textes == [TEXTE_OFFRE]
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == ("Acme", "Data Engineer", "Lyon")


def test_sans_ville_extractible_l_offre_saisie_est_quand_meme_creee(monter, engine):
    reponse = monter(ExtracteurSimule(ExtractionIndisponible("panne"))).post(
        "/api/offres",
        json={"texte": TEXTE_OFFRE, "entreprise": "Acme", "titre": "Data Engineer"},
    )

    assert reponse.status_code == 201


def test_une_offre_deja_connue_par_son_url_n_appelle_pas_l_extraction(monter, compter):
    client = monter(ExtracteurSimule(COMPLETE))
    client.post("/api/offres", json={"url": URL, "entreprise": "Acme", "titre": "Data Engineer"})
    extracteur = ExtracteurSimule(ExtractionEchouee("ne doit pas être appelé"))
    pages = PagesSimulees()
    client.app.state.extracteur, client.app.state.pages = extracteur, pages

    reponse = client.post("/api/offres", json={"url": URL})

    assert reponse.status_code == 200
    assert extracteur.textes == [] and pages.urls == []
    assert compter(OffreCanonique) == 1


def test_les_champs_extraits_passent_par_la_deduplication(monter, compter):
    client = monter(ExtracteurSimule(COMPLETE))
    premiere = client.post(
        "/api/offres",
        json={
            "texte": "autre texte",
            "entreprise": "Brasserie Numérique",
            "titre": "Ingénieur Data",
            "ville": "Lyon",
        },
    )

    seconde = client.post("/api/offres", json={"texte": TEXTE_OFFRE})

    assert seconde.status_code == 200
    assert seconde.json()["offre_id"] == premiere.json()["offre_id"]
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 2


def test_sans_entreprise_ni_titre_extraits_la_reponse_est_422_et_nomme_les_champs(monter, compter):
    reponse = monter(ExtracteurSimule(OffreExtraite(ville="Lyon"))).post(
        "/api/offres", json={"texte": "Bonjour"}
    )

    assert reponse.status_code == 422
    detail = reponse.json()["detail"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert "entreprise" in detail["message"]
    assert compter(OffreCanonique) == 0


def test_seul_le_champ_encore_manquant_est_nomme(monter):
    reponse = monter(ExtracteurSimule(OffreExtraite(titre="Ingénieur data"))).post(
        "/api/offres", json={"texte": "Bonjour"}
    )

    assert reponse.status_code == 422
    assert reponse.json()["detail"]["champs_manquants"] == ["entreprise"]


def test_un_texte_colle_sans_aucun_champ_passe_par_le_modele_sur_cassette(
    monter, engine, socle_sur_cassettes
):
    reponse = monter(ExtracteurLLM(socle_sur_cassettes)).post(
        "/api/offres", json={"texte": TEXTE_OFFRE}
    )

    assert reponse.status_code == 201
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Brasserie Numérique",
            "Ingénieur data",
            "Lyon",
        )


def test_un_echec_de_l_extraction_donne_422_et_nomme_les_champs_a_saisir(monter, compter):
    reponse = monter(ExtracteurSimule(ExtractionEchouee("sortie invalide"))).post(
        "/api/offres", json={"texte": "Bonjour", "titre": "Ingénieur data"}
    )

    assert reponse.status_code == 422
    assert reponse.json()["detail"]["champs_manquants"] == ["entreprise"]
    assert compter(OffreCanonique) == 0


def test_une_url_inconnue_est_recuperee_puis_extraite(monter, engine):
    extracteur = ExtracteurSimule(COMPLETE)
    page = "Page : Ingénieur data chez Brasserie Numérique. " * 10
    pages = PagesSimulees(page)

    reponse = monter(extracteur, pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 201
    assert pages.urls == [URL]
    assert extracteur.textes == [page]
    with Session(engine) as session:
        apparition = session.scalars(select(Apparition)).one()
        assert apparition.url == URL
        assert apparition.texte == "Le texte de l'Offre, nettoyé."


def test_une_erreur_reseau_donne_502_avec_un_message_explicite(monter, compter):
    pages = PagesSimulees(PageInaccessible("Le délai est dépassé en lisant la page de exemple."))

    reponse = monter(ExtracteurSimule(COMPLETE), pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 502
    detail = reponse.json()["detail"]
    assert "délai" in detail["message"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert compter(OffreCanonique) == 0


def test_une_candidature_a_la_main_depuis_un_texte_extrait_l_offre(monter, engine):
    reponse = monter(ExtracteurSimule(COMPLETE)).post(
        "/api/candidatures", json={"texte": TEXTE_OFFRE}
    )

    assert reponse.status_code == 201
    with Session(engine) as session:
        assert session.scalars(select(OffreCanonique)).one().titre == "Ingénieur data"


def test_une_candidature_a_la_main_sans_champs_extractibles_donne_422(monter):
    reponse = monter(ExtracteurSimule(OffreExtraite())).post("/api/candidatures", json={"url": URL})

    assert reponse.status_code == 422
    assert reponse.json()["detail"]["champs_manquants"] == ["entreprise", "titre"]


def test_une_erreur_reseau_sur_une_candidature_donne_502(monter):
    reponse = monter(
        ExtracteurSimule(COMPLETE), PagesSimulees(PageInaccessible("injoignable"))
    ).post("/api/candidatures", json={"url": URL})

    assert reponse.status_code == 502


def test_le_json_ld_de_la_page_passe_avant_le_modele(monter, engine):
    ld = OffreExtraite(
        entreprise="Brasserie Numérique", titre="Ingénieur data", ville="Lyon", texte="Texte LD"
    )
    extracteur = ExtracteurSimule(ExtractionIndisponible("ne doit pas être appelé"))
    pages = PagesSimulees(Page("Texte de la page", offre=ld))

    reponse = monter(extracteur, pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 201
    assert extracteur.textes == []
    with Session(engine) as session:
        assert session.scalars(select(OffreCanonique)).one().titre == "Ingénieur data"
        assert session.scalars(select(Apparition)).one().texte == "Texte LD"


def test_le_json_ld_donne_le_contrat_et_le_teletravail_de_l_offre(monter, engine):
    ld = OffreExtraite(
        entreprise="Brasserie Numérique",
        titre="Ingénieur data",
        ville="Lyon",
        contrat="cdd",
        teletravail="full_remote",
        texte="Texte LD",
    )
    pages = PagesSimulees(Page("Texte de la page", offre=ld))

    reponse = monter(ExtracteurSimule(), pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 201
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.contrat, offre.teletravail) == ("cdd", "full_remote")


SAISIE_COMPLETE = {
    "url": URL,
    "entreprise": "Brasserie SAS",
    "titre": "Data Engineer",
    "ville": "Nantes",
}


def test_le_json_ld_donne_le_contrat_meme_quand_entreprise_titre_et_ville_sont_saisis(
    monter, engine
):
    ld = OffreExtraite(entreprise="Autre", titre="Autre titre", contrat="cdd", texte="Texte LD")
    extracteur = ExtracteurSimule(ExtractionIndisponible("ne doit pas être appelé"))
    pages = PagesSimulees(Page("Texte de la page", offre=ld))

    reponse = monter(extracteur, pages).post("/api/offres", json=SAISIE_COMPLETE)

    assert reponse.status_code == 201
    assert extracteur.textes == []  # le modèle n'est pas appelé : le JSON-LD est déterministe
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Brasserie SAS",
            "Data Engineer",
            "Nantes",
        )
        assert offre.contrat == "cdd"
        assert session.scalars(select(Apparition)).one().texte is None


def test_une_page_inaccessible_n_empeche_pas_une_offre_saisie_en_entier(monter, engine):
    pages = PagesSimulees(PageInaccessible("réseau"))

    reponse = monter(ExtracteurSimule(), pages).post("/api/offres", json=SAISIE_COMPLETE)

    assert reponse.status_code == 201
    with Session(engine) as session:
        assert session.scalars(select(OffreCanonique)).one().contrat is None


def test_le_modele_ne_complete_que_ce_qui_manque_au_json_ld(monter, engine):
    ld = OffreExtraite(entreprise="Brasserie Numérique", titre="Ingénieur data")
    extracteur = ExtracteurSimule(OffreExtraite(entreprise="Autre", ville="Lyon"))
    pages = PagesSimulees(Page("Texte de la page" * 20, offre=ld))

    reponse = monter(extracteur, pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 201
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Brasserie Numérique",
            "Ingénieur data",
            "Lyon",
        )


def test_une_page_quasi_vide_demande_de_coller_le_texte(monter, compter):
    pages = PagesSimulees("Chargement...")
    extracteur = ExtracteurSimule(COMPLETE)

    reponse = monter(extracteur, pages).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 422
    detail = reponse.json()["detail"]
    assert "collez le texte" in detail["message"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert extracteur.textes == []
    assert compter(OffreCanonique) == 0


def test_une_page_vide_n_empeche_pas_une_offre_saisie_en_entier(monter, compter):
    reponse = monter(ExtracteurSimule(COMPLETE), PagesSimulees("Chargement...")).post(
        "/api/offres", json={"url": URL, "entreprise": "Acme", "titre": "Data Engineer"}
    )

    assert reponse.status_code == 201


SANS_TEXTE = OffreExtraite(entreprise="Brasserie Numérique", titre="Ingénieur data", ville="Lyon")
PAGE_SANS_OFFRE = "Menu. Rechercher une offre. Mon espace. " * 10


def test_une_page_sans_corps_d_offre_n_est_jamais_stockee_comme_texte(monter, compter):
    reponse = monter(ExtracteurSimule(SANS_TEXTE), PagesSimulees(PAGE_SANS_OFFRE)).post(
        "/api/offres", json={"url": URL}
    )

    assert reponse.status_code == 422
    detail = reponse.json()["detail"]
    assert "collez le texte" in detail["message"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert compter(OffreCanonique) == 0


def test_une_page_sans_corps_d_offre_cree_l_offre_saisie_sans_texte(monter, engine):
    reponse = monter(ExtracteurSimule(SANS_TEXTE), PagesSimulees(PAGE_SANS_OFFRE)).post(
        "/api/offres", json={"url": URL, "entreprise": "Acme", "titre": "Data Engineer"}
    )

    assert reponse.status_code == 201
    with Session(engine) as session:
        assert session.scalars(select(Apparition)).one().texte is None
        assert session.scalars(select(OffreCanonique)).one().ville == "Lyon"


def test_un_json_ld_sans_description_cree_l_offre_sans_texte(monter, engine):
    ld = OffreExtraite(entreprise="Brasserie Numérique", titre="Ingénieur data", ville="Lyon")

    reponse = monter(ExtracteurSimule(), PagesSimulees(Page(PAGE_SANS_OFFRE, offre=ld))).post(
        "/api/offres", json={"url": URL}
    )

    assert reponse.status_code == 201
    with Session(engine) as session:
        assert session.scalars(select(Apparition)).one().texte is None


def test_un_texte_colle_reste_tel_quel_meme_sans_corps_extrait(monter, engine):
    reponse = monter(ExtracteurSimule(SANS_TEXTE)).post("/api/offres", json={"texte": TEXTE_OFFRE})

    assert reponse.status_code == 201
    with Session(engine) as session:
        assert session.scalars(select(Apparition)).one().texte == TEXTE_OFFRE


@pytest.fixture
def lever(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "ats" / "lever_eu_offre.json"
    offre = json.loads(fixture.read_text(encoding="utf-8"))
    identifiant = offre["id"]
    client = ClientEnregistre(
        {
            f"https://api.lever.co/v0/postings/cadence-exemple/{identifiant}": Reponse(404),
            f"https://api.eu.lever.co/v0/postings/cadence-exemple/{identifiant}": Reponse(
                200, offre
            ),
        }
    )
    return {"lever": Lever(client)}, f"https://jobs.eu.lever.co/cadence-exemple/{identifiant}"


def test_une_url_d_ats_reconnu_passe_par_l_adaptateur_avant_la_page_et_le_modele(
    monter, engine, lever
):
    registre, url = lever
    extracteur = ExtracteurSimule(ExtractionIndisponible("ne doit pas être appelé"))
    pages = PagesSimulees(PageInaccessible("ne doit pas être appelée"))

    reponse = monter(extracteur, pages, registre).post("/api/offres", json={"url": url})

    assert reponse.status_code == 201
    assert extracteur.textes == [] and pages.urls == []
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert offre.titre == "Database Engineer"
        assert offre.cle_ats is not None
        assert "Cadence Exemple" in session.scalars(select(Apparition)).one().texte


def test_l_api_d_un_ats_donne_le_contrat_et_le_teletravail_de_l_offre(monter, engine):
    identifiant = "602465370084639"
    api = f"https://api.smartrecruiters.com/v1/companies/conseilexemple/postings/{identifiant}"
    fixture = Path(__file__).parent / "fixtures" / "ats" / "smartrecruiters_offre.json"
    client = ClientEnregistre({api: Reponse(200, json.loads(fixture.read_text(encoding="utf-8")))})
    url = f"https://jobs.smartrecruiters.com/ConseilExemple/{identifiant}-charge"

    reponse = monter(
        ExtracteurSimule(), PagesSimulees(), {"smartrecruiters": SmartRecruiters(client)}
    ).post("/api/offres", json={"url": url})

    assert reponse.status_code == 201
    with Session(engine) as session:
        offre = session.scalars(select(OffreCanonique)).one()
        assert (offre.contrat, offre.teletravail) == ("cdi", None)


def test_un_ats_qui_ne_connait_plus_l_offre_replie_sur_la_page(monter, engine, lever):
    registre, url = lever
    registre = {"lever": Lever(ClientEnregistre({}), regions=())}
    pages = PagesSimulees("Texte de la page " * 20)

    reponse = monter(ExtracteurSimule(COMPLETE), pages, registre).post(
        "/api/offres", json={"url": url}
    )

    assert reponse.status_code == 201
    assert pages.urls == [url]


def test_un_modele_indisponible_donne_503_et_nomme_les_champs(monter, compter):
    reponse = monter(ExtracteurSimule(ExtractionIndisponible("fournisseur injoignable"))).post(
        "/api/offres", json={"texte": TEXTE_OFFRE}
    )

    assert reponse.status_code == 503
    detail = reponse.json()["detail"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert "indisponible" in detail["message"]
    assert compter(OffreCanonique) == 0


def test_un_llm_non_configure_donne_503_et_non_500(client_web, tmp_path, engine):
    client = client_web(
        job_queue=App(connector=InMemoryConnector()), registre_ats={}, pages=PagesSimulees()
    )
    client.app.dependency_overrides[get_session] = lambda: Session(engine)

    reponse = client.post("/api/offres", json={"texte": TEXTE_OFFRE})

    assert reponse.status_code == 503
    assert reponse.json()["detail"]["champs_manquants"] == ["entreprise", "titre"]


def test_une_sortie_inutilisable_du_modele_est_journalisee(monter, caplog):
    erreur = ExtractionEchouee("sortie invalide : pas de champs")

    monter(ExtracteurSimule(erreur)).post("/api/offres", json={"texte": TEXTE_OFFRE})

    assert any("inutilisable" in m for m in caplog.messages)


def test_les_indices_de_la_page_sont_transmis_au_modele(monter):
    indices = IndicesPage(titre_page="Ingénieur data", h1="Ingénieur data (H/F)")
    extracteur = ExtracteurSimule(COMPLETE)
    pages = PagesSimulees(
        Page("Ingénieur data (H/F)\n" + "Texte de l'Offre. " * 20, indices=indices)
    )

    monter(extracteur, pages).post("/api/offres", json={"url": URL})

    assert extracteur.indices == [indices]


def test_un_titre_d_une_autre_offre_ne_cree_jamais_d_offre_et_demande_le_texte(monter, compter):
    echec = ExtractionEchouee("titre sans rapport avec le h1")

    reponse = monter(ExtracteurSimule(echec)).post("/api/offres", json={"url": URL})

    assert reponse.status_code == 422
    detail = reponse.json()["detail"]
    assert "collez le texte" in detail["message"]
    assert detail["champs_manquants"] == ["entreprise", "titre"]
    assert compter(OffreCanonique) == 0


def test_l_identifiant_de_compte_d_une_url_thales_collee_n_est_ni_journalise_ni_stocke(
    monter, engine, caplog
):
    caplog.set_level("INFO", logger="assistant_emploi")
    offre = "https://careers.thalesgroup.com/fr/fr/job/R0900001/Data-Scientist-F-H"
    pages = PagesSimulees(PageInaccessible("403"))  # l'échec est journalisé avec l'URL

    reponse = monter(ExtracteurSimule(COMPLETE), pages).post(
        "/api/offres",
        json={
            "url": offre + "?utm_source=x&userId=fictif",
            "entreprise": "Thales",
            "titre": "Data Scientist",
            "ville": "Paris",
        },
    )

    assert reponse.status_code == 201
    assert offre in caplog.text
    assert "userId" not in caplog.text
    with Session(engine) as session:
        assert session.scalars(select(Apparition)).one().url == offre
