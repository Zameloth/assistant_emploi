"""Adaptateurs ATS : réponses enregistrées (anonymisées) dans `tests/fixtures/ats`."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from assistant_emploi.collecte.ats import (
    Ashby,
    BoardInconnu,
    ClientEnregistre,
    ErreurAts,
    Greenhouse,
    Lever,
    Recruitee,
    Reponse,
    SmartRecruiters,
    Teamtailor,
    Workable,
    registre_ats,
)
from assistant_emploi.collecte.url import analyser_url

FIXTURES = Path(__file__).parent / "fixtures" / "ats"


def _json(nom: str):
    return json.loads((FIXTURES / nom).read_text(encoding="utf-8"))


# --- Greenhouse -----------------------------------------------------------------------------

_GH = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs"


def test_greenhouse_liste_un_board_normalise():
    client = ClientEnregistre({f"{_GH}?content=true": Reponse(200, _json("greenhouse_board.json"))})

    hybride, distant, generique = Greenhouse(client).lister("exemple-robotique")

    assert hybride.cle_ats == "greenhouse:exemple-robotique:2106255280"
    assert hybride.intitule == "Ingénieur IA (H/F)"
    assert hybride.entreprise == "Exemple Robotique"
    assert hybride.lieu == "Paris, France"
    assert hybride.langue == "fr"
    assert hybride.url_candidature == (
        "https://job-boards.greenhouse.io/exemple-robotique/jobs/2106255280"
    )
    assert hybride.texte.startswith("Rejoignez l'équipe IA de Exemple Robotique")
    assert "- Entraîner des modèles" in hybride.texte
    assert "<" not in hybride.texte
    assert distant.langue == "en"


def test_greenhouse_sans_metadata_n_a_pas_de_contrat():
    client = ClientEnregistre({f"{_GH}?content=true": Reponse(200, _json("greenhouse_board.json"))})

    offres = Greenhouse(client).lister("exemple-robotique")

    assert [o.contrat for o in offres] == [None, None, None]


def test_greenhouse_deduit_le_teletravail_du_lieu_ou_de_l_intitule_seulement():
    client = ClientEnregistre({f"{_GH}?content=true": Reponse(200, _json("greenhouse_board.json"))})

    offres = Greenhouse(client).lister("exemple-robotique")

    # Phrase explicite du texte : non stockée ; « Remote » dans le lieu ; texte d'entreprise.
    assert [o.teletravail for o in offres] == [None, "full_remote", None]


@pytest.mark.parametrize(
    ("valeur", "attendu"),
    [("Hybrid", "hybride"), ("Onsite", "sur_site"), ("Remote", "full_remote"), ("Autre", None)],
)
def test_greenhouse_lit_le_workplace_type_des_metadonnees(valeur, attendu):
    board = _json("greenhouse_board.json")
    board["jobs"][2]["metadata"] = [
        {"id": 2, "name": "Workplace Type", "value": valeur, "value_type": "single_select"}
    ]
    client = ClientEnregistre({f"{_GH}?content=true": Reponse(200, board)})

    offre = Greenhouse(client).lister("exemple-robotique")[2]

    assert offre.teletravail == attendu
    assert offre.contrat is None  # « Workplace Type » n'est pas un contrat


def test_greenhouse_lit_le_contrat_dans_les_metadonnees_quand_il_y_en_a():
    board = _json("greenhouse_board.json")
    board["jobs"][0]["metadata"] = [
        {"id": 1, "name": "Type de contrat", "value": "CDI", "value_type": "single_select"}
    ]
    client = ClientEnregistre({f"{_GH}?content=true": Reponse(200, board)})

    assert Greenhouse(client).lister("exemple-robotique")[0].contrat == "cdi"


def test_greenhouse_recupere_une_offre_par_son_id():
    client = ClientEnregistre({f"{_GH}/2106255280": Reponse(200, _json("greenhouse_offre.json"))})

    offre = Greenhouse(client).recuperer("exemple-robotique", "2106255280")

    assert offre.cle_ats == "greenhouse:exemple-robotique:2106255280"
    assert "Déployer en production" in offre.texte


def test_greenhouse_distingue_offre_retiree_et_board_inconnu():
    client = ClientEnregistre(
        {
            f"{_GH}/1": Reponse(404, _json("greenhouse_offre_inconnue.json")),
            "https://boards-api.greenhouse.io/v1/boards/inconnu/jobs?content=true": Reponse(
                404, _json("greenhouse_board_inconnu.json")
            ),
        }
    )
    greenhouse = Greenhouse(client)

    assert greenhouse.recuperer("exemple-robotique", "1") is None
    with pytest.raises(BoardInconnu):
        greenhouse.lister("inconnu")


def test_un_statut_inattendu_est_une_erreur_de_l_ats():
    client = ClientEnregistre({f"{_GH}/1": Reponse(503)})

    with pytest.raises(ErreurAts):
        Greenhouse(client).recuperer("exemple-robotique", "1")


# --- Lever ----------------------------------------------------------------------------------

_LEVER_US = "https://api.lever.co/v0/postings/lumen-exemple"
_LEVER_EU = "https://api.eu.lever.co/v0/postings/cadence-exemple"


def test_lever_liste_un_board_us_normalise():
    client = ClientEnregistre(
        {f"{_LEVER_US}?mode=json": Reponse(200, _json("lever_us_board.json"))}
    )

    stage, stage_hybride, cdi = Lever(client).lister("lumen-exemple", entreprise="Lumen Exemple")

    assert stage.cle_ats == "lever:lumen-exemple:8c022583-619d-5a12-a3dc-27f6d6635752"
    assert stage.intitule == "Stagiaire Machine Learning"
    assert stage.entreprise == "Lumen Exemple"
    assert stage.lieu == "Paris"
    assert stage.url_candidature.endswith("/8c022583-619d-5a12-a3dc-27f6d6635752/apply")
    assert "Vous\n- Master en cours en informatique" in stage.texte
    assert [o.contrat for o in (stage, stage_hybride, cdi)] == ["stage", "stage", "cdi"]
    # `onsite` (écrit ainsi par Lever), `hybrid`.
    assert [o.teletravail for o in (stage, stage_hybride, cdi)] == [
        "sur_site",
        "hybride",
        "sur_site",
    ]
    assert [o.langue for o in (stage, stage_hybride, cdi)] == ["fr", "en", "fr"]


def test_lever_essaie_l_instance_ue_quand_le_slug_est_inconnu_aux_etats_unis():
    offre_ue = _json("lever_eu_offre.json")
    ue = offre_ue["id"]
    client = ClientEnregistre(
        {
            f"https://api.lever.co/v0/postings/cadence-exemple/{ue}": Reponse(
                404, _json("lever_inconnu.json")
            ),
            f"{_LEVER_EU}/{ue}": Reponse(200, offre_ue),
            f"{_LEVER_EU}?mode=json": Reponse(200, _json("lever_eu_board.json")),
            "https://api.lever.co/v0/postings/cadence-exemple?mode=json": Reponse(404),
            "https://api.lever.co/v0/postings/absent?mode=json": Reponse(404),
            "https://api.eu.lever.co/v0/postings/absent?mode=json": Reponse(404),
        }
    )
    lever = Lever(client)

    offre = lever.recuperer("cadence-exemple", ue)
    board = lever.lister("cadence-exemple")

    assert offre.url_candidature.startswith("https://jobs.eu.lever.co/cadence-exemple/")
    assert (offre.contrat, offre.teletravail) == (None, "hybride")
    assert [o.teletravail for o in board] == ["hybride", "full_remote", "hybride"]
    assert board[2].contrat is None  # pas de `commitment` dans cette Offre
    with pytest.raises(BoardInconnu):
        lever.lister("absent")
    assert Lever(client, regions=("eu",)).recuperer("cadence-exemple", ue) is not None


# --- Ashby ----------------------------------------------------------------------------------


def test_ashby_liste_un_board_et_retrouve_une_offre_par_son_id():
    client = ClientEnregistre(
        {
            "https://api.ashbyhq.com/posting-api/job-board/atelier-exemple": Reponse(
                200, _json("ashby_board.json")
            )
        }
    )
    ashby = Ashby(client)

    distant, hybride, sans_mode = ashby.lister("atelier-exemple", entreprise="Atelier Exemple")
    retrouvee = ashby.recuperer(
        "atelier-exemple", hybride.cle_ats.split(":")[2].upper(), entreprise="Atelier Exemple"
    )

    assert hybride.cle_ats == "ashby:atelier-exemple:7d046887-9cad-5a90-8c0e-9bd54e14751f"
    assert hybride.entreprise == "Atelier Exemple"
    assert hybride.lieu == "Paris"
    assert hybride.contrat is None  # `FullTime` est un temps de travail
    assert hybride.langue == "fr"
    assert hybride.url_candidature.endswith("/application")
    assert retrouvee == hybride
    # `workplaceType` : Remote, Hybrid ; `null` sans `isRemote` : texte générique, rien d'explicite.
    assert [o.teletravail for o in (distant, hybride, sans_mode)] == [
        "full_remote",
        "hybride",
        None,
    ]
    assert ashby.recuperer("atelier-exemple", "absent") is None


def test_le_drapeau_is_remote_d_ashby_ne_dit_pas_full_remote():
    board = _json("ashby_board.json")
    for job in board["jobs"]:
        job.update(workplaceType=None, isRemote=True, title="Ingénieur ML", location="Paris")
        job["descriptionPlain"] = "Poste au sein de l'équipe data."
    client = ClientEnregistre(
        {"https://api.ashbyhq.com/posting-api/job-board/atelier-exemple": Reponse(200, board)}
    )

    offres = Ashby(client).lister("atelier-exemple")

    assert [o.teletravail for o in offres] == [None] * len(offres)


# --- SmartRecruiters ------------------------------------------------------------------------

_SR = "https://api.smartrecruiters.com/v1/companies"
_SR_PAGE = f"{_SR}/ConseilExemple/postings?limit=100&offset=0&country=fr"
_SR_1, _SR_2 = "602465370084639", "115242772632578"


def _sr_client(**en_plus):
    return ClientEnregistre(
        {
            _SR_PAGE: Reponse(200, _json("smartrecruiters_board.json")),
            f"{_SR}/ConseilExemple/postings/{_SR_1}": Reponse(
                200, _json("smartrecruiters_offre.json")
            ),
            f"{_SR}/ConseilExemple/postings/{_SR_2}": Reponse(
                200, _json("smartrecruiters_offre_2.json")
            ),
            **en_plus,
        }
    )


def test_smartrecruiters_liste_le_board_francais_avec_le_detail_de_chaque_offre():
    client = _sr_client()

    premiere, seconde = SmartRecruiters(client).lister("ConseilExemple")

    assert premiere.cle_ats == f"smartrecruiters:conseilexemple:{_SR_1}"
    assert premiere.intitule == "Chargé de services généraux (H/F)"
    assert premiere.entreprise == "Conseil Exemple"
    assert premiere.lieu == "Paris, IDF, France"
    assert premiere.contrat == "cdi"  # `typeOfEmployment.id` ; le libellé dit « Full-time »
    assert premiere.teletravail is None  # phrase du texte : le modèle la lira
    assert premiere.langue == "fr"
    assert premiere.texte.startswith("Conseil Exemple accompagne ses clients")
    assert "- Entraîner des modèles" in premiere.texte
    assert premiere.url_candidature.endswith("-charge-de-services-generaux-h-f?oga=true")
    assert seconde.teletravail is None
    assert client.appels[0] == _SR_PAGE


def test_smartrecruiters_sans_filtre_de_pays_liste_tout_le_board():
    client = ClientEnregistre(
        {
            f"{_SR}/ConseilExemple/postings?limit=100&offset=0": Reponse(
                200, _json("smartrecruiters_board.json")
            ),
            f"{_SR}/ConseilExemple/postings/{_SR_1}": Reponse(
                200, _json("smartrecruiters_offre.json")
            ),
            f"{_SR}/ConseilExemple/postings/{_SR_2}": Reponse(
                200, _json("smartrecruiters_offre_2.json")
            ),
        }
    )

    assert len(SmartRecruiters(client).lister("ConseilExemple", pays=None)) == 2


def test_smartrecruiters_une_liste_tronquee_est_une_erreur_et_non_une_liste_complete():
    board = _json("smartrecruiters_board.json")
    board["totalFound"] = 5  # l'ATS annonce plus d'Offres qu'il n'en rend
    for suite in (Reponse(404), Reponse(200, _json("smartrecruiters_vide.json"))):
        client = _sr_client(
            **{
                _SR_PAGE: Reponse(200, board),
                f"{_SR}/ConseilExemple/postings?limit=100&offset=2&country=fr": suite,
            }
        )

        with pytest.raises(ErreurAts):
            SmartRecruiters(client).lister("ConseilExemple")


def test_smartrecruiters_slug_inconnu_est_une_liste_vide_distincte_d_une_erreur():
    client = ClientEnregistre(
        {
            f"{_SR}/Inconnu/postings?limit=100&offset=0&country=fr": Reponse(
                200, _json("smartrecruiters_vide.json")
            ),
            f"{_SR}/Panne/postings?limit=100&offset=0&country=fr": Reponse(500),
        }
    )
    smartrecruiters = SmartRecruiters(client)

    with pytest.raises(BoardInconnu):
        smartrecruiters.lister("Inconnu")
    with pytest.raises(ErreurAts):
        smartrecruiters.lister("Panne")


def test_le_drapeau_remote_de_smartrecruiters_ne_dit_pas_full_remote():
    offre = _json("smartrecruiters_offre.json")
    offre["location"].update(remote=True, hybrid=False)
    client = ClientEnregistre({f"{_SR}/conseilexemple/postings/{_SR_1}": Reponse(200, offre)})

    assert SmartRecruiters(client).recuperer("conseilexemple", _SR_1).teletravail != "full_remote"


def test_smartrecruiters_recupere_une_offre_par_son_id():
    client = _sr_client(
        **{
            f"{_SR}/ConseilExemple/postings/1": Reponse(
                404, _json("smartrecruiters_offre_inconnue.json")
            ),
            # `analyser_url` donne le slug en minuscules, que SmartRecruiters accepte.
            f"{_SR}/conseilexemple/postings/{_SR_1}": Reponse(
                200, _json("smartrecruiters_offre.json")
            ),
        }
    )
    smartrecruiters = SmartRecruiters(client)

    assert smartrecruiters.recuperer("conseilexemple", _SR_1).langue == "fr"
    assert smartrecruiters.recuperer("ConseilExemple", "1") is None


# --- Workable -------------------------------------------------------------------------------

_WORKABLE = "https://apply.workable.com/api/v1/widget/accounts"


def test_workable_liste_le_board_et_retrouve_une_offre_par_son_shortcode():
    client = ClientEnregistre(
        {
            f"{_WORKABLE}/labo-exemple?details=true": Reponse(200, _json("workable_board.json")),
            f"{_WORKABLE}/dormant?details=true": Reponse(
                200, {"name": "Compte Dormant", "description": None, "jobs": []}
            ),
            f"{_WORKABLE}/absent?details=true": Reponse(404),
        }
    )
    workable = Workable(client)

    offres = workable.lister("labo-exemple")
    offre = workable.recuperer("labo-exemple", "C648C355BF")

    premiere = offres[0]
    assert premiere.cle_ats == "workable:labo-exemple:F68B5276CA"
    assert premiere.entreprise == "Laboratoire Exemple"
    assert premiere.lieu == "Paris, Île-de-France, France"
    assert premiere.contrat is None  # « Full-time » est un temps de travail
    assert premiere.teletravail == "full_remote"  # « Remote » dans l'intitulé, pas le drapeau
    assert premiere.langue == "en"
    assert "- Build pipelines" in premiere.texte
    assert premiere.url_candidature.endswith("/apply")
    assert offre.lieu == "France"
    assert workable.recuperer("labo-exemple", "inconnu") is None
    assert workable.lister("dormant") == []
    with pytest.raises(BoardInconnu):
        workable.lister("absent")


def test_un_texte_remote_first_ne_donne_pas_de_teletravail_stocke():
    board = _json("workable_board.json")
    for job in board["jobs"]:
        job["title"] = "Ingénieur ML"
        job["telecommuting"] = False
        job["description"] = "<p>Nous sommes une entreprise remote-first et fully remote.</p>"
    client = ClientEnregistre({f"{_WORKABLE}/labo-exemple?details=true": Reponse(200, board)})

    offres = Workable(client).lister("labo-exemple")

    assert [o.teletravail for o in offres] == [None] * len(offres)


def test_le_drapeau_telecommuting_de_workable_ne_dit_pas_full_remote():
    board = _json("workable_board.json")
    for job in board["jobs"]:
        job["title"] = "Ingénieur ML"
        job["description"] = "<p>Poste au sein de l'équipe data.</p>"
        job["telecommuting"] = True
    client = ClientEnregistre({f"{_WORKABLE}/labo-exemple?details=true": Reponse(200, board)})

    offres = Workable(client).lister("labo-exemple")

    assert [o.teletravail for o in offres] == [None] * len(offres)


# --- Teamtailor -----------------------------------------------------------------------------

_TT = "https://studio-exemple.teamtailor.com/jobs.json"


def test_telecommute_de_teamtailor_ne_dit_pas_full_remote():
    flux = _json("teamtailor_board.json")
    for item in flux["items"]:
        item["_jobposting"]["jobLocationType"] = "TELECOMMUTE"
        item["title"] = "Ingénieur ML"
        item["content_html"] = "<p>Poste au sein de l'équipe data.</p>"
    client = ClientEnregistre({_TT: Reponse(200, flux)})

    offres = Teamtailor(client).lister("studio-exemple")

    assert [o.teletravail for o in offres] == [None, None, None]


def test_teamtailor_liste_le_flux_et_prend_l_id_numerique_des_urls():
    client = ClientEnregistre(
        {
            _TT: Reponse(200, _json("teamtailor_board.json")),
            "https://absent.teamtailor.com/jobs.json": Reponse(404),
        }
    )
    teamtailor = Teamtailor(client)

    cdi, contractor, stage = teamtailor.lister("studio-exemple")

    # `items[].id` est un UUID : l'ID des URL est `_jobposting.identifier.value`.
    assert cdi.cle_ats == "teamtailor:studio-exemple:3549640"
    assert cdi.entreprise == "Studio Exemple"  # sans l'espace final du flux
    assert cdi.lieu == "Paris, FR"
    assert cdi.teletravail is None  # phrase du texte : le modèle la lira
    assert cdi.langue == "fr"
    assert "- Entraîner des modèles" in cdi.texte
    assert cdi.url_candidature == (
        "https://studio-exemple.teamtailor.com/jobs/3549640-directeur-rice-des-operations-cdi"
    )
    assert [o.contrat for o in (cdi, contractor, stage)] == [None, "freelance", "stage"]
    assert [o.teletravail for o in (contractor, stage)] == [None, None]
    with pytest.raises(BoardInconnu):
        teamtailor.lister("absent")


def test_teamtailor_retrouve_l_offre_d_une_url_de_la_page_carriere():
    client = ClientEnregistre({_TT: Reponse(200, _json("teamtailor_board.json"))})
    url = "https://studio-exemple.teamtailor.com/jobs/4544162-software-engineer-intern"
    reference = analyser_url(url)

    offre = Teamtailor(client).recuperer(reference.slug, reference.id_offre)

    assert offre.intitule == "Software Engineer Intern"
    assert offre.cle_ats == reference.cle_ats
    assert Teamtailor(client).recuperer("studio-exemple", "1") is None


# --- Recruitee ------------------------------------------------------------------------------

_RC = "https://atelier-fictif.recruitee.com/api/offers"


def test_le_drapeau_remote_de_recruitee_ne_dit_pas_full_remote():
    board = _json("recruitee_board.json")
    for offre in board["offers"]:
        offre.update(remote=True, hybrid=False, on_site=False, title="Ingénieur ML")
    client = ClientEnregistre({f"{_RC}/": Reponse(200, board)})

    offres = Recruitee(client).lister("atelier-fictif")

    assert "full_remote" not in {o.teletravail for o in offres}


def test_recruitee_liste_le_board_et_recupere_une_offre_par_son_slug():
    client = ClientEnregistre(
        {
            f"{_RC}/": Reponse(200, _json("recruitee_board.json")),
            f"{_RC}/ingenieur-donnees-stage": Reponse(200, _json("recruitee_offre.json")),
            f"{_RC}/retiree": Reponse(404, _json("recruitee_inconnu.json")),
            "https://absent.recruitee.com/api/offers/": Reponse(404),
        }
    )
    recruitee = Recruitee(client)

    stage, sur_site = recruitee.lister("atelier-fictif")
    offre = recruitee.recuperer("atelier-fictif", "ingenieur-donnees-stage")

    assert stage.cle_ats == "recruitee:atelier-fictif:ingenieur-donnees-stage"
    assert stage.entreprise == "Atelier Fictif"
    assert stage.lieu == "Paris, Île-de-France, France"
    assert stage.contrat == "stage"
    assert stage.langue == "fr"
    assert "- Entraîner des modèles" in stage.texte
    assert stage.texte.endswith("Vous maîtrisez SQL et Python.")
    assert stage.url_candidature.endswith("/o/ingenieur-donnees-stage/c/new")
    assert (stage.teletravail, sur_site.teletravail) == ("hybride", "sur_site")
    assert sur_site.contrat == "cdi"
    assert offre == stage
    assert recruitee.recuperer("atelier-fictif", "retiree") is None
    with pytest.raises(BoardInconnu):
        recruitee.lister("absent")


# --- Registre -------------------------------------------------------------------------------


def test_le_registre_couvre_les_ats_que_l_analyseur_d_url_reconnait():
    from assistant_emploi.collecte.url import _ATS

    registre = registre_ats(ClientEnregistre({}))

    # Workday n'est pas un ATS à API publique : il passe par le CXS (autre ticket).
    assert set(registre) == {nom for nom, _ in _ATS} - {"workday"}
    assert all(ats.nom == nom for nom, ats in registre.items())


# --- Date de publication ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lister", "attendue"),
    [
        (  # Greenhouse : `updated_at`, la date de la dernière mise à jour publiée
            lambda: Greenhouse(
                ClientEnregistre(
                    {f"{_GH}?content=true": Reponse(200, _json("greenhouse_board.json"))}
                )
            ).lister("exemple-robotique"),
            datetime(2026, 11, 10, 17, 5, 32, tzinfo=UTC),
        ),
        (  # Lever : `createdAt`, en millisecondes
            lambda: Lever(
                ClientEnregistre(
                    {f"{_LEVER_US}?mode=json": Reponse(200, _json("lever_us_board.json"))}
                )
            ).lister("lumen-exemple"),
            datetime.fromtimestamp(1793632572046 / 1000, UTC),
        ),
        (  # Ashby : `publishedAt`
            lambda: Ashby(
                ClientEnregistre(
                    {
                        "https://api.ashbyhq.com/posting-api/job-board/atelier-exemple": Reponse(
                            200, _json("ashby_board.json")
                        )
                    }
                )
            ).lister("atelier-exemple"),
            datetime(2026, 11, 26, 15, 57, 25, 216000, tzinfo=UTC),
        ),
        (  # SmartRecruiters : `releasedDate`
            lambda: SmartRecruiters(_sr_client()).lister("ConseilExemple"),
            datetime(2026, 12, 2, 17, 35, 28, 727000, tzinfo=UTC),
        ),
        (  # Workable : `published_on`, une date sans heure
            lambda: Workable(
                ClientEnregistre(
                    {
                        f"{_WORKABLE}/labo-exemple?details=true": Reponse(
                            200, _json("workable_board.json")
                        )
                    }
                )
            ).lister("labo-exemple"),
            datetime(2026, 5, 29, tzinfo=UTC),
        ),
        (  # Teamtailor : `date_published`
            lambda: Teamtailor(
                ClientEnregistre({_TT: Reponse(200, _json("teamtailor_board.json"))})
            ).lister("studio-exemple"),
            datetime(2026, 12, 2, 13, 51, 51, tzinfo=UTC),
        ),
        (  # Recruitee : `published_at`, au format « 2026-11-17 15:16:17 UTC »
            lambda: Recruitee(
                ClientEnregistre({f"{_RC}/": Reponse(200, _json("recruitee_board.json"))})
            ).lister("atelier-fictif"),
            datetime(2026, 11, 17, 15, 16, 17, tzinfo=UTC),
        ),
    ],
)
def test_chaque_ats_donne_la_date_de_publication_de_ses_offres(lister, attendue):
    assert lister()[0].publiee_le == attendue


def test_la_premiere_publication_n_est_jamais_une_mise_a_jour():
    # Greenhouse date `publiee_le` de sa dernière mise à jour (filtre du premier passage), mais
    # donne aussi `first_published`, la vraie date de publication.
    greenhouse = Greenhouse(
        ClientEnregistre({f"{_GH}?content=true": Reponse(200, _json("greenhouse_board.json"))})
    ).lister("exemple-robotique")[0]
    assert greenhouse.publiee_le == datetime(2026, 11, 10, 17, 5, 32, tzinfo=UTC)
    assert greenhouse.premiere_publication_le == datetime(2026, 9, 16, 9, 59, 52, tzinfo=UTC)

    # Recruitee se rabat sur `updated_at` sans `published_at` : ce n'est pas une publication.
    board = _json("recruitee_board.json")
    del board["offers"][0]["published_at"]
    recruitee = Recruitee(ClientEnregistre({f"{_RC}/": Reponse(200, board)})).lister(
        "atelier-fictif"
    )[0]
    assert recruitee.publiee_le is not None
    assert recruitee.premiere_publication_le is None

    # Un ATS dont la date est déjà celle de la publication (Lever : `createdAt`) la donne.
    lever = Lever(
        ClientEnregistre({f"{_LEVER_US}?mode=json": Reponse(200, _json("lever_us_board.json"))})
    ).lister("lumen-exemple")[0]
    assert lever.premiere_publication_le == lever.publiee_le
