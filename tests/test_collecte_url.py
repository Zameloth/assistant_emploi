import pytest

from assistant_emploi.collecte.url import (
    ReferenceUrl,
    analyser_url,
    normaliser_url,
    url_sans_identifiant_de_compte,
)


def test_url_greenhouse_donne_un_id_ats():
    reference = analyser_url("https://boards.greenhouse.io/acme/jobs/4012345006")

    assert reference == ReferenceUrl(source="greenhouse", cle_ats="greenhouse:acme:4012345006")


@pytest.mark.parametrize(
    ("url", "source", "cle_ats"),
    [
        (
            "https://job-boards.greenhouse.io/acme/jobs/4012345006?gh_src=abc",
            "greenhouse",
            "greenhouse:acme:4012345006",
        ),
        (
            "https://jobs.lever.co/acme/5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
            "lever",
            "lever:acme:5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
        ),
        (
            "https://jobs.eu.lever.co/acme/5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33/apply",
            "lever",
            "lever:acme:5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
        ),
        (
            "https://jobs.ashbyhq.com/acme/0a1b2c3d-4e5f-6789-abcd-ef0123456789",
            "ashby",
            "ashby:acme:0a1b2c3d-4e5f-6789-abcd-ef0123456789",
        ),
        (
            "https://jobs.smartrecruiters.com/AcmeCorp/743999912345678-data-engineer",
            "smartrecruiters",
            "smartrecruiters:acmecorp:743999912345678",
        ),
        (
            "https://apply.workable.com/acme/j/A1B2C3D4E5/",
            "workable",
            "workable:acme:A1B2C3D4E5",
        ),
        (
            "https://acme.teamtailor.com/jobs/5551234-ingenieur-data",
            "teamtailor",
            "teamtailor:acme:5551234",
        ),
        (
            "https://acme.teamtailor.com/fr/jobs/5551234-ingenieur-data",
            "teamtailor",
            "teamtailor:acme:5551234",
        ),
        (
            "https://acme.recruitee.com/o/ingenieur-data-h-f",
            "recruitee",
            "recruitee:acme:ingenieur-data-h-f",
        ),
        (
            "https://acme.wd3.myworkdayjobs.com/en-US/External/job/Paris/Data-Engineer_R-102345",
            "workday",
            "workday:acme:R-102345",
        ),
        (
            "https://acme.wd3.myworkdayjobs.com/External/job/Paris-La-Defense/Data-Engineer_JR0012345-1",
            "workday",
            "workday:acme:JR0012345-1",
        ),
    ],
)
def test_url_ats_supportes_donnent_un_id_ats(url, source, cle_ats):
    assert analyser_url(url) == ReferenceUrl(source=source, cle_ats=cle_ats)


@pytest.mark.parametrize(
    ("url", "source", "cle_source"),
    [
        ("https://www.linkedin.com/jobs/view/3912345678/", "linkedin", "linkedin:3912345678"),
        (
            "https://fr.linkedin.com/jobs/view/data-engineer-at-acme-3912345678?trk=x",
            "linkedin",
            "linkedin:3912345678",
        ),
        (
            "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=3912345678",
            "linkedin",
            "linkedin:3912345678",
        ),
        ("https://fr.indeed.com/viewjob?jk=a1b2c3d4e5f60718", "indeed", "indeed:a1b2c3d4e5f60718"),
        (
            "https://www.indeed.com/jobs?q=data&vjk=a1b2c3d4e5f60718",
            "indeed",
            "indeed:a1b2c3d4e5f60718",
        ),
        (
            "https://www.hellowork.com/fr-fr/emplois/71234567.html?utm_source=alerte",
            "hellowork",
            "hellowork:71234567",
        ),
        ("https://hellowork.com/fr-fr/emplois/71234567.html", "hellowork", "hellowork:71234567"),
        (
            "https://candidat.francetravail.fr/offres/recherche/detail/9460647?at_medium=CMP",
            "francetravail",
            "francetravail:9460647",
        ),
        (
            "https://candidat.francetravail.fr/offres/recherche/detail/190ABCD",
            "francetravail",
            "francetravail:190ABCD",
        ),
        ("https://orange.jobs/fr/fr/job/IOS-2026-9001", "orange", "orange:IOS-2026-9001"),
        ("https://orange.jobs/fr/fr/job/IOS-2026-9001/", "orange", "orange:IOS-2026-9001"),
        # La forme où mène la redirection des emails : la référence, puis le slug du titre.
        (
            "https://orange.jobs/fr/fr/job/IOS-2026-9001/data-engineer-senior",
            "orange",
            "orange:IOS-2026-9001",
        ),
        (
            "https://careers.thalesgroup.com/fr/fr/job/R0900001/Data-Scientist-F-H",
            "thales",
            "thales:R0900001",
        ),
        (
            "https://careers.thalesgroup.com/fr/fr/job/r0900001/?utm_source=x&userId=fictif",
            "thales",
            "thales:R0900001",
        ),
        (
            "https://jobs.totalenergies.com/fr_FR/careers/JobDetail/Data-Scientist-H-F/90001?uid=x",
            "totalenergies",
            "totalenergies:90001",
        ),
        (
            "https://jobs.totalenergies.com/en_US/careers/JobDetail/Data-Scientist-M-F/90001/",
            "totalenergies",
            "totalenergies:90001",
        ),
        (
            "https://www.groupecreditagricole.jobs/fr/nos-offres-emploi/2026-900001/",
            "credit_agricole",
            "credit_agricole:2026-900001",
        ),
        (
            "https://emploi.groupecreditagricole.jobs/fr/nos-offres-emploi/2026-900001/",
            "credit_agricole",
            "credit_agricole:2026-900001",
        ),
        (
            "https://www.groupecreditagricole.jobs/fr/nos-offres-emploi/2026-900001/?idOrigine=516",
            "credit_agricole",
            "credit_agricole:2026-900001",
        ),
        (
            "https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst/3456/90000000001"
            "?utm_source=jobalert&utm_medium=email",
            "loreal",
            "loreal:90000000001",
        ),
        (
            "https://www.welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris",
            "wttj",
            "wttj:acme-fictif/data-engineer_paris",
        ),
        (
            "https://welcometothejungle.com/en/companies/acme-fictif/jobs/data-engineer_paris"
            "?q=abc&o=def",
            "wttj",
            "wttj:acme-fictif/data-engineer_paris",
        ),
    ],
)
def test_url_de_source_donne_un_id_source(url, source, cle_source):
    assert analyser_url(url) == ReferenceUrl(source=source, cle_source=cle_source)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.example.com/careers/data-engineer",
        "https://www.linkedin.com/company/acme/",
        "https://boards.greenhouse.io/acme",
        "https://www.hellowork.com/fr-fr/",
        "https://www.hellowork.com/fr-fr/emploi/recherche.html?k=data",
        "https://emails.hellowork.com/clic/abc/3/def/ghi",
        "https://candidat.francetravail.fr/offres/recherche?motsCles=data",
        "https://candidat.francetravail.fr/rechercheoffre/alertesemploi",
        "https://orange.jobs/fr/fr/search",
        "https://careers.thalesgroup.com/fr/fr/search-results",
        "https://careers.thalesgroup.com/fr/fr/job/Data-Scientist-F-H",
        "https://jobs.totalenergies.com/ltrk/jeton-fictif",
        "https://jobs.totalenergies.com/fr_FR/careers/SearchJobs",
        "https://jobs.totalenergies.com/fr_FR/careers/JobDetail/Data-Scientist-H-F",
        "https://www.groupecreditagricole.jobs/?LCID=1036",
        "https://careers.loreal.com/fr/search-jobs",
        "https://www.welcometothejungle.com/fr/companies/acme-fictif",
        "https://www.welcometothejungle.com/fr/jobs",
        "https://t.welcometothejungle.com/ls/click?upn=abc",
        "pas une url",
        "",
    ],
)
def test_url_non_reconnue_donne_none(url):
    assert analyser_url(url) is None


def test_deux_ats_au_meme_slug_et_au_meme_id_ne_collisionnent_pas():
    greenhouse = analyser_url("https://boards.greenhouse.io/acme/jobs/5551234")
    smartrecruiters = analyser_url("https://jobs.smartrecruiters.com/acme/5551234-data-engineer")
    teamtailor = analyser_url("https://acme.teamtailor.com/jobs/5551234-data-engineer")

    cles = {greenhouse.cle_ats, smartrecruiters.cle_ats, teamtailor.cle_ats}

    assert len(cles) == 3


def test_url_linkedin_des_emails_dalerte_est_reconnue():
    reference = analyser_url("https://www.linkedin.com/comm/jobs/view/3912345678/?trackingId=x")

    assert reference == ReferenceUrl(source="linkedin", cle_source="linkedin:3912345678")


def test_url_workday_de_candidature_garde_lid_complet():
    base = "https://acme.wd3.myworkdayjobs.com/en-US/External/job/Paris/Data-Engineer_REQ_12345"

    assert analyser_url(base) == ReferenceUrl(source="workday", cle_ats="workday:acme:REQ_12345")
    assert analyser_url(base + "/apply") == analyser_url(base)


def test_url_greenhouse_embarquee_est_reconnue():
    reference = analyser_url("https://boards.greenhouse.io/embed/job_app?for=Acme&token=4012345006")

    assert reference == ReferenceUrl(source="greenhouse", cle_ats="greenhouse:acme:4012345006")


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.lever.co/acme/5F1C2A7E-8B3D-4C6E-9A10-2D7E4B9C1F33",
        "https://jobs.ashbyhq.com/acme/5F1C2A7E-8B3D-4C6E-9A10-2D7E4B9C1F33",
    ],
)
def test_luuid_des_ats_est_normalise_en_minuscules(url):
    reference = analyser_url(url)

    assert reference.cle_ats.endswith(":5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33")


def test_normaliser_url_ignore_fragment_tracking_et_casse_de_lhote():
    brute = "https://Example.com/careers/1/?utm_source=x&id=7&utm_medium=y&gclid=z#apply"

    assert normaliser_url(brute) == "https://example.com/careers/1?id=7"
    assert normaliser_url(brute) == normaliser_url("https://example.com/careers/1?id=7")


def test_normaliser_url_d_une_offre_wttj_ignore_toute_la_requete():
    # L'URL collée depuis le navigateur retrouve celle de l'alerte (`url_normalisee`).
    collee = (
        "https://www.welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris"
        "?q=abc&o=def"
    )
    alerte = "https://welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris"

    assert normaliser_url(collee) == normaliser_url(alerte + "?sp_ref=x&utm_source=y")
    assert "?" not in normaliser_url(collee)


@pytest.mark.parametrize("parametre", ["userId", "userid", "autreIdentifiant"])
@pytest.mark.parametrize("chemin", ["/fr/fr/job/R0900001/Data-Scientist-F-H", "/fr/fr/profil"])
def test_normaliser_url_du_site_thales_ne_garde_que_le_chemin(parametre, chemin):
    # L'URL d'arrivée d'un email porte un identifiant de compte.
    base = f"https://careers.thalesgroup.com{chemin}"

    assert normaliser_url(f"{base}?utm_source=x&{parametre}=fictif#apply") == base


@pytest.mark.parametrize(
    "prefixe",
    ["https://careers.thalesgroup.com", "careers.thalesgroup.com", "//Careers.Thalesgroup.com"],
)
def test_une_url_thales_collee_meme_sans_schema_perd_son_identifiant_de_compte(prefixe):
    url = url_sans_identifiant_de_compte(prefixe + "/fr/fr/job/R0900001/x?userId=fictif")

    assert url.lower() == prefixe.lower() + "/fr/fr/job/r0900001/x"


def test_l_url_d_une_offre_totalenergies_perd_son_identifiant_de_compte():
    offre = "https://jobs.totalenergies.com/fr_FR/careers/JobDetail/Data-Scientist-H-F/90001"

    assert normaliser_url(offre + "?uid=fictif") == offre
    assert url_sans_identifiant_de_compte(offre + "?uid=fictif") == offre


def test_une_url_d_un_autre_site_est_gardee_telle_quelle():
    url = "https://Example.com/offre/?id=7&next=careers.thalesgroup.com"

    assert url_sans_identifiant_de_compte(url) == url


def test_l_id_de_la_source_d_une_url_linkedin_est_donne_par_la_reference():
    reference = analyser_url("https://www.linkedin.com/comm/jobs/view/4000000001/?trackingId=x")

    assert reference is not None and reference.id_source == "4000000001"
    assert (
        analyser_url("https://boards.greenhouse.io/lumenanalytics/jobs/1000002").id_source is None
    )  # type: ignore[union-attr]
