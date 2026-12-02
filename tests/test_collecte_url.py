import pytest

from assistant_emploi.collecte.url import ReferenceUrl, analyser_url


def test_url_greenhouse_donne_un_id_ats():
    reference = analyser_url("https://boards.greenhouse.io/acme/jobs/4012345006")

    assert reference == ReferenceUrl(source="greenhouse", cle_ats="ats:acme:4012345006")


@pytest.mark.parametrize(
    ("url", "source", "cle_ats"),
    [
        (
            "https://job-boards.greenhouse.io/acme/jobs/4012345006?gh_src=abc",
            "greenhouse",
            "ats:acme:4012345006",
        ),
        (
            "https://jobs.lever.co/acme/5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
            "lever",
            "ats:acme:5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
        ),
        (
            "https://jobs.eu.lever.co/acme/5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33/apply",
            "lever",
            "ats:acme:5f1c2a7e-8b3d-4c6e-9a10-2d7e4b9c1f33",
        ),
        (
            "https://jobs.ashbyhq.com/acme/0a1b2c3d-4e5f-6789-abcd-ef0123456789",
            "ashby",
            "ats:acme:0a1b2c3d-4e5f-6789-abcd-ef0123456789",
        ),
        (
            "https://jobs.smartrecruiters.com/AcmeCorp/743999912345678-data-engineer",
            "smartrecruiters",
            "ats:acmecorp:743999912345678",
        ),
        (
            "https://apply.workable.com/acme/j/A1B2C3D4E5/",
            "workable",
            "ats:acme:A1B2C3D4E5",
        ),
        (
            "https://acme.teamtailor.com/jobs/5551234-ingenieur-data",
            "teamtailor",
            "ats:acme:5551234",
        ),
        (
            "https://acme.teamtailor.com/fr/jobs/5551234-ingenieur-data",
            "teamtailor",
            "ats:acme:5551234",
        ),
        (
            "https://acme.recruitee.com/o/ingenieur-data-h-f",
            "recruitee",
            "ats:acme:ingenieur-data-h-f",
        ),
        (
            "https://acme.wd3.myworkdayjobs.com/en-US/External/job/Paris/Data-Engineer_R-102345",
            "workday",
            "ats:acme:R-102345",
        ),
        (
            "https://acme.wd3.myworkdayjobs.com/External/job/Paris-La-Defense/Data-Engineer_JR0012345-1",
            "workday",
            "ats:acme:JR0012345-1",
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
        "pas une url",
        "",
    ],
)
def test_url_non_reconnue_donne_none(url):
    assert analyser_url(url) is None
