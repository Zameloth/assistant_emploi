"""Workday CXS : la liste d'un tenant (POST paginé), le détail d'une Offre et l'enrichissement par
le lien d'une Offre `*.myworkdayjobs.com`, sur des réponses réelles nettoyées."""

from datetime import UTC, datetime

import pytest
from sites_carriere_support import (
    ROBOTS_WORKDAY,
    TransportEnregistre,
    client_poli,
    corps,
    json_enregistre,
)

from assistant_emploi.collecte.ats import Reponse
from assistant_emploi.collecte.ats.enrichissement import recuperer_par_lien
from assistant_emploi.collecte.ats.port import ErreurAts
from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnMemoire, HoteBloque
from assistant_emploi.collecte.sites_carriere.workday import WorkdayCxs
from assistant_emploi.collecte.url import analyser_url

HOTE = "helios.wd3.myworkdayjobs.com"
CXS = f"https://{HOTE}/wday/cxs/helios/Carrieres"
FRANCE = "54c5b6971ffb4bf0b116fe7651ec789a"
URL_CONFIG = f"{CXS}/jobs?searchText=data&locationCountry={FRANCE}"
DETAIL = f"{CXS}/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1"


def _page(offset: int) -> str:
    return corps(
        appliedFacets={"locationCountry": [FRANCE]}, limit=2, offset=offset, searchText="data"
    )


def _transport(autres: dict | None = None) -> TransportEnregistre:
    return TransportEnregistre(
        {
            ("POST", f"{CXS}/jobs", _page(0)): json_enregistre("workday_liste_p1.json"),
            ("POST", f"{CXS}/jobs", _page(2)): json_enregistre("workday_liste_p2.json"),
            ("GET", DETAIL): json_enregistre("workday_detail.json"),
            **(autres or {}),
        },
        robots={HOTE: ROBOTS_WORKDAY},
    )


def _workday(transport, **options) -> WorkdayCxs:
    # Les réponses enregistrées sont raccourcies à 2 Offres par page (20 en vrai).
    return WorkdayCxs(client_poli(transport), **{"taille_page": 2, **options})


def test_le_board_est_le_tenant_de_l_hote():
    board = _workday(_transport()).board(URL_CONFIG)

    assert (board.ats, board.cle) == ("workday", "workday:helios")


def test_la_liste_lit_toutes_les_pages_avec_la_recherche_et_les_facettes_de_l_url():
    transport = _transport()
    # Workday ne donne le total qu'en première page (0 ensuite) : la dernière page est courte.
    liste = _workday(transport).lister(URL_CONFIG, entreprise="Helios", connues=lambda _: set())

    assert liste.complete
    assert [o.cle_ats for o in liste.offres] == [
        "workday:helios:R0900001-1",
        "workday:helios:R0900002-2",
        "workday:helios:R0900003-1",
        "workday:helios:R0900004-1",
    ]
    assert liste.offres[0].detail == DETAIL
    assert liste.offres[0].offre is None  # la liste ne donne pas le texte


def test_la_cle_d_une_offre_listee_est_celle_de_son_url_publique():
    liste = _workday(_transport()).lister(URL_CONFIG, entreprise="Helios", connues=lambda _: set())
    publique = (
        f"https://{HOTE}/fr-FR/Carrieres/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1"
    )

    assert analyser_url(publique).cle_ats == liste.offres[0].cle_ats


def test_la_liste_s_arrete_a_la_premiere_page_sans_offre_nouvelle():
    transport = _transport()
    liste = _workday(transport).lister(
        URL_CONFIG, entreprise="Helios", connues=lambda cles: set(cles)
    )

    assert not liste.complete
    assert len(transport.appels("POST")) == 1


def test_la_liste_s_arrete_au_plafond_de_pages():
    transport = _transport()
    liste = _workday(transport, pages_max=1).lister(
        URL_CONFIG, entreprise="Helios", connues=lambda _: set()
    )

    assert not liste.complete
    assert len(liste.offres) == 2


def test_le_detail_donne_l_offre_complete():
    workday = _workday(_transport())
    listee = workday.lister(URL_CONFIG, entreprise="Helios", connues=lambda _: set()).offres[0]

    offre = workday.detailler(listee, entreprise="Helios")

    assert offre.cle_ats == "workday:helios:R0900001-1"
    assert offre.intitule == "Data Scientist - Vision embarquée (H/F)"
    assert offre.entreprise == "Helios"
    assert offre.lieu == "Lyon, France"
    assert offre.teletravail == "hybride"
    assert "Entraîner des modèles de vision embarquée" in offre.texte
    assert "<li>" not in offre.texte
    assert offre.url_candidature == (
        f"https://{HOTE}/Carrieres/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1"
    )
    assert offre.premiere_publication_le == datetime(2026, 12, 18, tzinfo=UTC)
    assert offre.publiee_le == offre.premiere_publication_le


def test_une_offre_retiree_n_a_plus_de_detail():
    workday = _workday(_transport({("GET", DETAIL): Reponse(404, None, {}, "")}))
    listee = workday.lister(URL_CONFIG, entreprise="Helios", connues=lambda _: set()).offres[0]

    assert workday.detailler(listee, entreprise="Helios") is None


def test_un_statut_inattendu_est_une_erreur_du_site():
    workday = _workday(_transport({("GET", DETAIL): Reponse(500, None, {}, "")}))
    listee = workday.lister(URL_CONFIG, entreprise="Helios", connues=lambda _: set()).offres[0]

    with pytest.raises(ErreurAts):
        workday.detailler(listee, entreprise="Helios")


@pytest.mark.parametrize(
    "lien",
    [
        f"https://{HOTE}/fr-FR/Carrieres/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1",
        f"https://{HOTE}/Carrieres/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1/apply",
    ],
)
def test_une_offre_dont_le_lien_mene_a_workday_est_enrichie_par_cxs(lien):
    transport = _transport()
    registre = {"workday": _workday(transport)}

    offre = recuperer_par_lien(lien, registre, entreprise="Helios")

    assert offre is not None and offre.cle_ats == "workday:helios:R0900001-1"
    assert "Entraîner des modèles" in offre.texte
    assert transport.appels() == [DETAIL]  # jamais la page HTML, que le robots.txt interdit ici


def test_l_enrichissement_workday_respecte_les_memes_regles():
    blocages = BlocagesEnMemoire()
    transport = _transport({("GET", DETAIL): Reponse(429, None, {}, "")})
    registre = {"workday": WorkdayCxs(client_poli(transport, blocages))}
    lien = f"https://{HOTE}/Carrieres/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1"

    with pytest.raises(HoteBloque):
        recuperer_par_lien(lien, registre, entreprise="Helios")
    with pytest.raises(HoteBloque):
        recuperer_par_lien(lien, registre, entreprise="Helios")

    assert transport.appels() == [DETAIL]
    assert blocages.motif(HOTE) is not None


def test_un_lien_workday_d_un_tenant_dont_le_robots_txt_interdit_cxs_n_est_pas_demande():
    transport = TransportEnregistre({}, robots={HOTE: "User-agent: *\nDisallow: /wday/\n"})
    registre = {"workday": _workday(transport)}
    lien = f"https://{HOTE}/Carrieres/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1"

    with pytest.raises(ErreurAts):
        recuperer_par_lien(lien, registre, entreprise="Helios")

    assert transport.appels() == []
