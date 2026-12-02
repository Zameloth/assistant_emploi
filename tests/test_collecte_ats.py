"""Adaptateurs ATS : réponses enregistrées (anonymisées) dans `tests/fixtures/ats`."""

import json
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
)

FIXTURES = Path(__file__).parent / "fixtures" / "ats"
_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards"


def _json(nom: str):
    return json.loads((FIXTURES / nom).read_text(encoding="utf-8"))


def test_greenhouse_liste_un_board_normalise():
    client = ClientEnregistre(
        {
            f"{_GREENHOUSE}/exemple-robotique/jobs?content=true": Reponse(
                200, _json("greenhouse_board.json")
            )
        }
    )

    offres = Greenhouse(client).lister("exemple-robotique")

    premiere = offres[0]
    assert len(offres) == 2
    assert premiere.cle_ats == "greenhouse:exemple-robotique:4001001"
    assert premiere.intitule == "Ingénieur IA (H/F)"
    assert premiere.entreprise == "Exemple Robotique"
    assert premiere.lieu == "Paris, France"
    assert premiere.contrat == "CDI"
    assert premiere.teletravail == "hybride"
    assert premiere.langue == "fr"
    assert premiere.url_candidature == (
        "https://job-boards.greenhouse.io/exemple-robotique/jobs/4001001"
    )
    assert premiere.texte.startswith("Rejoignez l'équipe IA d'Exemple Robotique")
    assert "- Entraîner des modèles" in premiere.texte
    assert "<" not in premiere.texte
    assert offres[1].langue == "en"
    assert offres[1].teletravail == "complet"


def test_greenhouse_recupere_une_offre_par_son_id():
    client = ClientEnregistre(
        {
            "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs/4001001": Reponse(
                200, _json("greenhouse_offre.json")
            )
        }
    )

    offre = Greenhouse(client).recuperer("exemple-robotique", "4001001")

    assert offre.cle_ats == "greenhouse:exemple-robotique:4001001"
    assert offre.intitule == "Ingénieur IA (H/F)"
    assert "Déployer en production" in offre.texte


def test_greenhouse_distingue_offre_retiree_et_board_inconnu():
    client = ClientEnregistre(
        {
            "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs/1": Reponse(404),
            "https://boards-api.greenhouse.io/v1/boards/inconnu/jobs?content=true": Reponse(404),
        }
    )
    greenhouse = Greenhouse(client)

    assert greenhouse.recuperer("exemple-robotique", "1") is None
    with pytest.raises(BoardInconnu):
        greenhouse.lister("inconnu")


def test_lever_liste_un_board_us_normalise():
    client = ClientEnregistre(
        {
            "https://api.lever.co/v0/postings/lumen-exemple?mode=json": Reponse(
                200, _json("lever_board.json")
            )
        }
    )

    offres = Lever(client).lister("lumen-exemple", entreprise="Lumen Exemple")

    premiere = offres[0]
    assert premiere.cle_ats == "lever:lumen-exemple:0a1b2c3d-1111-4a5b-8c9d-aaaaaaaaaaa1"
    assert premiere.intitule == "Ingénieur MLOps"
    assert premiere.entreprise == "Lumen Exemple"
    assert premiere.lieu == "Paris"
    assert premiere.contrat == "CDI"
    assert premiere.teletravail == "hybride"
    assert premiere.langue == "fr"
    assert "Vos missions\n- Automatiser les déploiements" in premiere.texte
    assert premiere.texte.endswith("Nous sommes une équipe inclusive.")
    assert premiere.url_candidature == (
        "https://jobs.lever.co/lumen-exemple/0a1b2c3d-1111-4a5b-8c9d-aaaaaaaaaaa1/apply"
    )
    assert offres[1].contrat == "stage"
    assert offres[1].teletravail == "sur_site"
    assert offres[1].langue == "en"


def test_lever_essaie_l_instance_ue_quand_le_slug_est_inconnu_aux_etats_unis():
    ue = "0a1b2c3d-1111-4a5b-8c9d-aaaaaaaaaaa1"
    client = ClientEnregistre(
        {
            f"https://api.lever.co/v0/postings/lumen-exemple/{ue}": Reponse(404),
            f"https://api.eu.lever.co/v0/postings/lumen-exemple/{ue}": Reponse(
                200, _json("lever_offre_ue.json")
            ),
            "https://api.lever.co/v0/postings/absent?mode=json": Reponse(404),
            "https://api.eu.lever.co/v0/postings/absent?mode=json": Reponse(404),
        }
    )
    lever = Lever(client)

    offre = lever.recuperer("lumen-exemple", ue)

    assert offre.url_candidature.startswith("https://jobs.eu.lever.co/lumen-exemple/")
    with pytest.raises(BoardInconnu):
        lever.lister("absent")
    assert Lever(client, regions=("eu",)).recuperer("lumen-exemple", ue) is not None


def test_ashby_liste_un_board_et_retrouve_une_offre_par_son_id():
    client = ClientEnregistre(
        {
            "https://api.ashbyhq.com/posting-api/job-board/atelier-exemple": Reponse(
                200, _json("ashby_board.json")
            )
        }
    )
    ashby = Ashby(client)

    offres = ashby.lister("atelier-exemple", entreprise="Atelier Exemple")
    offre = ashby.recuperer("atelier-exemple", "7E6D5C4B-2222-4AAA-9BBB-CCCCCCCCCC02")

    assert [o.intitule for o in offres] == ["AI Research Engineer", "Alternant Développeur (H/F)"]
    premiere = offres[0]
    assert premiere.cle_ats == "ashby:atelier-exemple:7e6d5c4b-1111-4aaa-9bbb-cccccccccc01"
    assert premiere.entreprise == "Atelier Exemple"
    assert premiere.lieu == "Paris, France"
    assert premiere.contrat == "temps plein"
    assert premiere.teletravail == "hybride"
    assert premiere.langue == "en"
    assert "- Train models" in premiere.texte
    assert premiere.url_candidature.endswith("/application")
    assert offre.contrat == "stage"
    assert offre.teletravail == "complet"
    assert offre.langue == "fr"
    assert ashby.recuperer("atelier-exemple", "absent") is None


_SR = "https://api.smartrecruiters.com/v1/companies"


def test_smartrecruiters_liste_le_board_avec_le_detail_de_chaque_offre():
    client = ClientEnregistre(
        {
            f"{_SR}/ConseilExemple/postings?limit=100&offset=0": Reponse(
                200, _json("smartrecruiters_board.json")
            ),
            f"{_SR}/ConseilExemple/postings/743999000000001": Reponse(
                200, _json("smartrecruiters_offre.json")
            ),
        }
    )

    (offre,) = SmartRecruiters(client).lister("ConseilExemple")

    assert offre.cle_ats == "smartrecruiters:conseilexemple:743999000000001"
    assert offre.intitule == "Consultant Data & IA"
    assert offre.entreprise == "Conseil Exemple"
    assert offre.lieu == "Paris, Île-de-France, France"
    assert offre.contrat == "CDI"
    assert offre.teletravail == "hybride"
    assert offre.langue == "fr"
    assert offre.texte.startswith("Conseil Exemple accompagne ses clients")
    assert "- Cadrer les besoins" in offre.texte
    assert offre.url_candidature.endswith("743999000000001-consultant-data-ia?oga=true")


def test_smartrecruiters_slug_inconnu_est_une_liste_vide_distincte_d_une_erreur():
    client = ClientEnregistre(
        {
            f"{_SR}/Inconnu/postings?limit=100&offset=0": Reponse(
                200, _json("smartrecruiters_vide.json")
            ),
            f"{_SR}/Panne/postings?limit=100&offset=0": Reponse(500),
        }
    )
    smartrecruiters = SmartRecruiters(client)

    with pytest.raises(BoardInconnu):
        smartrecruiters.lister("Inconnu")
    with pytest.raises(ErreurAts) as erreur:
        smartrecruiters.lister("Panne")
    assert not isinstance(erreur.value, BoardInconnu)


def test_smartrecruiters_recupere_une_offre_par_son_id():
    client = ClientEnregistre(
        {
            f"{_SR}/ConseilExemple/postings/743999000000001": Reponse(
                200, _json("smartrecruiters_offre.json")
            ),
            f"{_SR}/ConseilExemple/postings/1": Reponse(404),
        }
    )
    smartrecruiters = SmartRecruiters(client)

    assert smartrecruiters.recuperer("ConseilExemple", "743999000000001").langue == "fr"
    assert smartrecruiters.recuperer("ConseilExemple", "1") is None


_WORKABLE = "https://apply.workable.com/api/v1/widget/accounts"


def test_workable_liste_le_board_et_retrouve_une_offre_par_son_shortcode():
    client = ClientEnregistre(
        {
            f"{_WORKABLE}/labo-exemple?details=true": Reponse(200, _json("workable_board.json")),
            f"{_WORKABLE}/dormant?details=true": Reponse(200, _json("workable_dormant.json")),
            f"{_WORKABLE}/absent?details=true": Reponse(404),
        }
    )
    workable = Workable(client)

    offres = workable.lister("labo-exemple")
    offre = workable.recuperer("labo-exemple", "ZZ99YY88XX")

    premiere = offres[0]
    assert premiere.cle_ats == "workable:labo-exemple:AB12CD34EF"
    assert premiere.entreprise == "Laboratoire Exemple"
    assert premiere.lieu == "Paris, Île-de-France, France"
    assert premiere.contrat == "temps plein"
    assert premiere.teletravail is None
    assert premiere.langue == "en"
    assert "- Build pipelines" in premiere.texte
    assert premiere.url_candidature == "https://apply.workable.com/j/AB12CD34EF/apply"
    assert (offre.contrat, offre.teletravail, offre.lieu) == ("Contract", "complet", "France")
    assert workable.recuperer("labo-exemple", "inconnu") is None
    assert workable.lister("dormant") == []
    with pytest.raises(BoardInconnu):
        workable.lister("absent")


def test_teamtailor_liste_le_flux_jobs_json_et_retrouve_une_offre_par_son_id():
    client = ClientEnregistre(
        {
            "https://studio-exemple.teamtailor.com/jobs.json": Reponse(
                200, _json("teamtailor_board.json")
            ),
            "https://absent.teamtailor.com/jobs.json": Reponse(404),
        }
    )
    teamtailor = Teamtailor(client)

    offres = teamtailor.lister("studio-exemple")
    offre = teamtailor.recuperer("studio-exemple", "5550002")

    premiere = offres[0]
    assert premiere.cle_ats == "teamtailor:studio-exemple:5550001"
    assert premiere.entreprise == "Studio Exemple"
    assert premiere.lieu == "Paris, FR"
    assert premiere.contrat == "temps plein"
    assert premiere.teletravail == "hybride"
    assert premiere.langue == "fr"
    assert "- Concevoir des modèles" in premiere.texte
    assert premiere.url_candidature == (
        "https://studio-exemple.teamtailor.com/jobs/5550001-data-scientist-nlp"
    )
    assert (offre.contrat, offre.teletravail, offre.lieu) == ("freelance", "complet", "Lyon, FR")
    assert teamtailor.recuperer("studio-exemple", "1") is None
    with pytest.raises(BoardInconnu):
        teamtailor.lister("absent")


def test_recruitee_liste_le_board_et_recupere_une_offre_par_son_slug():
    client = ClientEnregistre(
        {
            "https://atelier-fictif.recruitee.com/api/offers/": Reponse(
                200, _json("recruitee_board.json")
            ),
            "https://atelier-fictif.recruitee.com/api/offers/ingenieur-donnees-ab12c": Reponse(
                200, _json("recruitee_offre.json")
            ),
            "https://atelier-fictif.recruitee.com/api/offers/retiree": Reponse(404),
            "https://absent.recruitee.com/api/offers/": Reponse(404),
        }
    )
    recruitee = Recruitee(client)

    offres = recruitee.lister("atelier-fictif")
    offre = recruitee.recuperer("atelier-fictif", "ingenieur-donnees-ab12c")

    premiere = offres[0]
    assert premiere.cle_ats == "recruitee:atelier-fictif:ingenieur-donnees-ab12c"
    assert premiere.entreprise == "Atelier Fictif"
    assert premiere.lieu == "Paris, Île-de-France, France"
    assert premiere.contrat == "CDI"
    assert premiere.teletravail == "hybride"
    assert premiere.langue == "fr"
    assert "- Collecter" in premiere.texte
    assert premiere.texte.endswith("Vous maîtrisez SQL et Python.")
    assert premiere.url_candidature.endswith("/o/ingenieur-donnees-ab12c/c/new")
    assert (offres[1].contrat, offres[1].teletravail) == ("stage", "complet")
    assert offre == premiere
    assert recruitee.recuperer("atelier-fictif", "retiree") is None
    with pytest.raises(BoardInconnu):
        recruitee.lister("absent")
