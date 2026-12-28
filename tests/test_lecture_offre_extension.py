"""« Lire cette Offre » (#128) : l'extension donne à l'app l'adresse de l'onglet, puis, sur le geste
de l'utilisateur, ce qu'elle a lu de la page. Les seams : les routes `/api/navigateur/offre` et
`/api/navigateur/offre/texte`, et la sélection de #112, qui rattrape une mise en file perdue."""

import json
from datetime import UTC, datetime

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from rattrapage_texte_support import au_golden_set, message_d_alerte
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.alertes.rattrapage_texte import offres_a_rattraper
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_session
from assistant_emploi.suivi.models import OffreTriee
from assistant_emploi.worker.rattrapage import offres_jugees_sur_un_extrait

VUE_LE = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
FRANCE_TRAVAIL = "https://candidat.francetravail.fr/offres/recherche/detail/123ABCD"
LINKEDIN = "https://www.linkedin.com/comm/jobs/view/4000000001/?trackingId=abc"
LINKEDIN_AFFICHEE = "https://www.linkedin.com/jobs/search/?currentJobId=4000000001&f_TPR=r86400"
GREENHOUSE = "https://boards.greenhouse.io/pixelia/jobs/4000001"
CARRIERE = "https://carrieres.example.com/offres/7"
JOB_POSTING = json.dumps(
    {
        "@type": "JobPosting",
        "title": "Data Scientist",
        "description": "<p>Vous entraînez des modèles.</p><ul><li>Python</li></ul>",
        "employmentType": "CDI",
        "jobLocation": {"address": {"addressLocality": "Lyon"}},
    }
)
DESCRIPTION = '<div class="show-more-less-html__markup"><p>Le poste.</p><p>Le profil.</p></div>'


@pytest.fixture
def connecteur():
    return InMemoryConnector()


@pytest.fixture
def client(engine, client_web, connecteur):
    client = client_web(job_queue=App(connector=connecteur))

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


def _offre(
    engine, *urls, texte=None, partiel=False, evaluee=True, alerte=False, eliminee=False
) -> int:
    """Une Offre vue à chacune de ces adresses, le `texte` sur la première, et son Adéquation
    faite sans texte complet."""
    with Session(engine) as session, session.begin():
        for rang, url in enumerate(urls):
            offre = enregistrer_offre(
                session,
                vue_le=VUE_LE,
                entreprise="Pixelia",
                titre="Data Scientist",
                url=url,
                texte=texte if rang == 0 else None,
                texte_partiel=partiel and rang == 0,
            ).offre
        if alerte:
            offre.apparitions[0].message_releve_id = message_d_alerte(session)
        if evaluee:
            session.add(
                Adequation(
                    offre_id=offre.id, evaluee_le=VUE_LE, etape="terminee",
                    version_prompt_pre_tri="v1", modele_pre_tri="faux", estimation=70, champs={},
                    eliminations=[], texte_complet=None if eliminee else False,
                    etape_elimination="pre_tri" if eliminee else None, alerte_immediate=False,
                )
            )  # fmt: skip
        return offre.id


def _de_l_onglet(client, url):
    reponse = client.post("/api/navigateur/offre", json={"url": url})
    assert reponse.status_code == 200
    return reponse.json()


def _lire(client, url, *, json_ld=(), description=None):
    return client.post(
        "/api/navigateur/offre/texte",
        json={"url": url, "json_ld": list(json_ld), "description": description},
    )


def _travaux(connecteur) -> list[dict]:
    return [t["args"] for t in connecteur.jobs.values()]


@pytest.mark.parametrize(
    ("connue", "affichee"),
    [
        (LINKEDIN, LINKEDIN_AFFICHEE),
        (FRANCE_TRAVAIL, FRANCE_TRAVAIL),
        (GREENHOUSE, GREENHOUSE.replace("boards.", "job-boards.") + "?gh_src=x"),
        (CARRIERE, CARRIERE + "/?utm_source=alerte#postuler"),
    ],
)
def test_l_offre_sans_texte_de_l_onglet_est_a_lire(engine, client, connue, affichee):
    offre_id = _offre(engine, connue)

    assert _de_l_onglet(client, affichee) == {
        "offre_id": offre_id,
        "entreprise": "Pixelia",
        "titre": "Data Scientist",
        "url_ats": None,
    }


def test_un_extrait_d_alerte_ne_dispense_pas_de_lire(engine, client):
    offre_id = _offre(engine, FRANCE_TRAVAIL, texte="Un extrait…", partiel=True)

    assert _de_l_onglet(client, FRANCE_TRAVAIL)["offre_id"] == offre_id


def test_une_offre_qui_a_son_texte_complet_n_est_pas_a_lire(engine, client):
    _offre(engine, GREENHOUSE, LINKEDIN, texte="Le texte complet.")

    assert _de_l_onglet(client, GREENHOUSE) is None
    assert _de_l_onglet(client, LINKEDIN) is None  # lu ailleurs : complet quand même


@pytest.mark.parametrize(
    "url",
    ["https://www.example.com/", "https://www.linkedin.com/feed/", "about:blank", "", "http://["],
)
def test_un_onglet_sans_offre_connue_n_a_rien_a_lire(engine, client, url):
    _offre(engine, LINKEDIN)

    assert _de_l_onglet(client, url) is None


def test_sur_linkedin_l_ats_connu_est_indique(engine, client):
    _offre(engine, LINKEDIN, GREENHOUSE)

    assert _de_l_onglet(client, LINKEDIN_AFFICHEE)["url_ats"] == GREENHOUSE
    assert _de_l_onglet(client, GREENHOUSE)["url_ats"] is None  # déjà sur l'ATS


def test_le_texte_lu_est_pose_et_l_adequation_relancee(engine, client, connecteur):
    offre_id = _offre(engine, LINKEDIN)

    reponse = _lire(client, LINKEDIN_AFFICHEE, json_ld=[JOB_POSTING], description=DESCRIPTION)

    assert reponse.status_code == 200
    assert reponse.json() == {"offre_id": offre_id, "adequation_relancee": True}
    assert _travaux(connecteur) == [{"offre_id": offre_id, "reevaluer": True}]
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        [apparition] = offre.apparitions
        assert offre.texte_retenu == "Vous entraînez des modèles.\nPython"  # le JSON-LD d'abord
        assert not offre.texte_retenu_partiel
        assert (offre.ville, offre.contrat) == ("Lyon", "cdi")
        assert apparition.texte_lu_le is not None
    assert _de_l_onglet(client, LINKEDIN) is None


@pytest.mark.parametrize("json_ld", [[], ["{ illisible"], ['{"@type": "JobPosting"}']])
def test_sans_description_dans_le_json_ld_le_bloc_de_la_page_est_lu(engine, client, json_ld):
    offre_id = _offre(engine, LINKEDIN)

    assert _lire(client, LINKEDIN, json_ld=json_ld, description=DESCRIPTION).status_code == 200

    with Session(engine) as session:
        assert session.get_one(OffreCanonique, offre_id).texte_retenu == "Le poste.\nLe profil."


def test_une_offre_jamais_evaluee_recoit_sa_premiere_adequation(engine, client, connecteur):
    offre_id = _offre(engine, LINKEDIN, evaluee=False)

    assert _lire(client, LINKEDIN, json_ld=[JOB_POSTING]).json()["adequation_relancee"] is True

    assert _travaux(connecteur) == [{"offre_id": offre_id}]


def _rattrapees_la_nuit(engine) -> list[int]:
    """Les Offres que l'une des deux tâches de nuit (#105, #112) remettrait en file."""
    return offres_a_rattraper(engine).a_remettre + offres_jugees_sur_un_extrait(engine)


@pytest.mark.parametrize(
    ("url", "etat"),
    [
        (FRANCE_TRAVAIL, {"texte": "Un extrait…", "partiel": True}),
        (CARRIERE, {}),
        (CARRIERE, {"eliminee": True}),
        (LINKEDIN, {}),  # collée à la main
        (LINKEDIN, {"alerte": True}),
    ],
)
def test_une_mise_en_file_perdue_est_rattrapee_une_fois_la_nuit(engine, client, url, etat):
    offre_id = _offre(engine, url, **etat)

    assert _lire(client, url, json_ld=[JOB_POSTING]).status_code == 200
    assert _rattrapees_la_nuit(engine) == [offre_id]

    with Session(engine) as session, session.begin():  # réévaluée, encore éliminée au Pré-tri
        session.add(
            Adequation(
                offre_id=offre_id, evaluee_le=datetime(2100, 1, 1, tzinfo=UTC), etape="terminee",
                version_prompt_pre_tri="v1", modele_pre_tri="faux", estimation=10, champs={},
                eliminations=[], etape_elimination="pre_tri", alerte_immediate=False,
            )
        )  # fmt: skip
    assert _rattrapees_la_nuit(engine) == []


@pytest.mark.parametrize("ecartee", ["decision", "golden"])
def test_une_offre_que_112_ne_reevalue_pas_garde_son_adequation(
    engine, client, connecteur, ecartee
):
    offre_id = _offre(engine, LINKEDIN, alerte=True)
    if ecartee == "golden":
        au_golden_set(engine, offre_id)
    else:
        with Session(engine) as session, session.begin():
            session.add(OffreTriee(offre_id=offre_id, decision="postulee", decidee_le=VUE_LE))

    reponse = _lire(client, LINKEDIN, json_ld=[JOB_POSTING])

    assert reponse.json() == {"offre_id": offre_id, "adequation_relancee": False}
    assert _travaux(connecteur) == []
    assert _rattrapees_la_nuit(engine) == []
    assert _de_l_onglet(client, LINKEDIN) is None  # le texte, lui, est posé


def test_une_page_sans_description_est_refusee_sans_rien_changer(engine, client, connecteur):
    _offre(engine, LINKEDIN)

    reponse = _lire(client, LINKEDIN, description="<div> </div>")

    assert reponse.status_code == 422
    assert "description" in reponse.json()["detail"]
    assert _travaux(connecteur) == []
    assert _de_l_onglet(client, LINKEDIN) is not None


def test_une_page_sans_offre_connue_ou_deja_lue_est_refusee(engine, client):
    _offre(engine, GREENHOUSE, texte="Le texte complet.")

    assert _lire(client, CARRIERE, json_ld=[JOB_POSTING]).status_code == 404
    assert _lire(client, GREENHOUSE, json_ld=[JOB_POSTING]).status_code == 409
