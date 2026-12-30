"""« Lire cette Offre » (#128) : l'extension donne à l'app l'adresse de l'onglet, puis, sur le geste
de l'utilisateur, ce qu'elle a lu de la page. Les seams : les routes `/api/navigateur/offre` et
`/api/navigateur/offre/texte`, et la sélection de #112, qui rattrape une mise en file perdue.

« Rattacher cette page » (#152) : la page de l'entreprise, inconnue, où « Postuler » a mené, par
`/api/offres/{id}/ouverture` et `/api/navigateur/offre/rattachement`."""

import json
from datetime import UTC, datetime, timedelta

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
from assistant_emploi.horloge import PARIS, HorlogeReglable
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


LE_MATIN = datetime(2026, 12, 30, 9, 0, tzinfo=PARIS)


def _ouvrir(client, offre_id, quand=LE_MATIN):
    """L'utilisateur ouvre la page de l'Offre depuis l'app."""
    client.app.state.horloge = HorlogeReglable(quand)
    assert client.post(f"/api/offres/{offre_id}/ouverture", json={}).status_code == 204


def _a_rattacher(client, url):
    reponse = client.post("/api/navigateur/offre/a-rattacher", json={"url": url})
    assert reponse.status_code == 200
    return reponse.json()


def _rattacher(client, offre_id, url, *, json_ld=(JOB_POSTING,), description=None):
    page = {"url": url, "json_ld": list(json_ld), "description": description}
    return client.post(
        "/api/navigateur/offre/rattachement", json={"offre_id": offre_id, "page": page}
    )


def _autre_offre(engine, url, **champs) -> int:
    with Session(engine) as session, session.begin():
        return enregistrer_offre(
            session, vue_le=VUE_LE, entreprise="Embrun", titre="Ingénieur ML", url=url, **champs
        ).offre.id


def _apparitions(engine, offre_id) -> list[tuple[str, str | None, str | None]]:
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        return [(a.source, a.url, a.texte) for a in offre.apparitions]


SOURCES_REFUSEES = [
    "https://www.linkedin.com/company/pixelia/",
    "https://fr.linkedin.com/jobs/view/4000000009/",
    "https://www.welcometothejungle.com/fr/companies/pixelia/jobs/data",
    "https://fr.indeed.com/viewjob?jk=abc",
    "https://www.hellowork.com/fr-fr/emplois/9.html",
    "https://www.linkedin.com./feed/",
]


def test_une_page_inconnue_est_proposee_a_la_derniere_offre_ouverte(engine, client):
    premiere = _offre(engine, LINKEDIN)
    seconde = _autre_offre(engine, "https://fr.indeed.com/viewjob?jk=abc")
    assert _a_rattacher(client, CARRIERE) is None  # aucune Offre ouverte

    _ouvrir(client, seconde)
    _ouvrir(client, premiere, LE_MATIN + timedelta(minutes=5))

    assert _a_rattacher(client, CARRIERE) == {
        "offre_id": premiere,
        "entreprise": "Pixelia",
        "titre": "Data Scientist",
        "deja_celle_de": None,
    }
    _ouvrir(client, seconde, LE_MATIN + timedelta(minutes=10))
    assert _a_rattacher(client, CARRIERE)["offre_id"] == seconde


def test_une_offre_ouverte_la_veille_n_est_plus_proposee(engine, client):
    _ouvrir(client, _offre(engine, LINKEDIN))

    client.app.state.horloge = HorlogeReglable(LE_MATIN + timedelta(hours=11))
    assert _a_rattacher(client, CARRIERE) is not None
    client.app.state.horloge = HorlogeReglable(LE_MATIN + timedelta(hours=24))
    assert _a_rattacher(client, CARRIERE) is None


def test_ouvrir_une_offre_inconnue_est_refuse(client):
    assert client.post("/api/offres/999/ouverture", json={}).status_code == 404


@pytest.mark.parametrize("url", [*SOURCES_REFUSEES, LINKEDIN, "about:blank", "", "http://["])
def test_rien_n_est_propose_ni_rattache_sur_une_source_refusee_ou_hors_du_web(
    engine, client, connecteur, url
):
    offre_id = _offre(engine, LINKEDIN)
    _ouvrir(client, offre_id)
    avant = _apparitions(engine, offre_id)

    assert _a_rattacher(client, url) is None
    assert _rattacher(client, offre_id, url).status_code == 422
    assert _apparitions(engine, offre_id) == avant
    assert _travaux(connecteur) == []


def test_le_rattachement_ajoute_l_apparition_et_relance_l_adequation(engine, client, connecteur):
    offre_id = _offre(engine, LINKEDIN)
    _ouvrir(client, offre_id)

    reponse = _rattacher(client, offre_id, CARRIERE + "?utm_source=linkedin")

    assert reponse.status_code == 200
    assert reponse.json() == {"offre_id": offre_id, "adequation_relancee": True}
    assert _travaux(connecteur) == [{"offre_id": offre_id, "reevaluer": True}]
    assert _apparitions(engine, offre_id)[1:] == [
        (
            "site_carriere",
            CARRIERE + "?utm_source=linkedin",
            "Vous entraînez des modèles.\nPython",
        )
    ]
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        assert (offre.ville, offre.contrat) == ("Lyon", "cdi")
        lien = offre.lien_de_candidature  # le site de l'entreprise, plus LinkedIn (#148)
        assert (lien.source, lien.url) == ("site_carriere", CARRIERE + "?utm_source=linkedin")
    assert _a_rattacher(client, CARRIERE) is None  # la page est maintenant connue


def test_une_page_d_ats_donne_sa_cle_et_sa_source_a_l_offre(engine, client):
    offre_id = _offre(engine, LINKEDIN)

    assert _rattacher(client, offre_id, GREENHOUSE).status_code == 200

    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, offre_id)
        assert offre.cle_ats == "greenhouse:pixelia:4000001"
        assert offre.lien_de_candidature.source == "greenhouse"


def test_un_rattachement_dont_la_mise_en_file_est_perdue_est_rattrape(engine, client):
    offre_id = _offre(engine, "https://fr.indeed.com/viewjob?jk=abc")

    assert _rattacher(client, offre_id, CARRIERE).status_code == 200

    assert _rattrapees_la_nuit(engine) == [offre_id]


def test_une_offre_decidee_est_rattachee_sans_nouvelle_adequation(engine, client, connecteur):
    offre_id = _offre(engine, LINKEDIN)
    with Session(engine) as session, session.begin():
        session.add(OffreTriee(offre_id=offre_id, decision="postulee", decidee_le=VUE_LE))

    reponse = _rattacher(client, offre_id, CARRIERE)

    assert reponse.json() == {"offre_id": offre_id, "adequation_relancee": False}
    assert len(_apparitions(engine, offre_id)) == 2
    assert _travaux(connecteur) == []
    assert _rattrapees_la_nuit(engine) == []


def test_une_offre_a_l_aveugle_le_reste(engine, client, connecteur, a_l_aveugle):
    offre_id = a_l_aveugle(_offre(engine, LINKEDIN))
    _ouvrir(client, offre_id)

    proposee = _a_rattacher(client, CARRIERE)
    reponse = _rattacher(client, offre_id, CARRIERE)

    assert proposee == {
        "offre_id": offre_id,
        "entreprise": "Pixelia",
        "titre": "Data Scientist",
        "deja_celle_de": None,
    }
    assert reponse.json() == {"offre_id": offre_id, "adequation_relancee": False}
    assert _travaux(connecteur) == []
    fiche = client.get(f"/api/offres/{offre_id}").json()
    assert fiche["a_l_aveugle"] is True
    assert fiche["adequation"] is None
    assert fiche["texte"] == "Vous entraînez des modèles.\nPython"


@pytest.mark.parametrize("par_le_polling", [False, True])
def test_la_page_d_une_autre_offre_est_refusee_avec_celle_ci(
    engine, client, connecteur, par_le_polling
):
    """Le polling connaît l'Offre par sa clé d'ATS, son URL menant parfois au site carrière."""
    offre_id = _offre(engine, LINKEDIN)
    autre = (
        _autre_offre(engine, CARRIERE, cle_ats="greenhouse:pixelia:4000001")
        if par_le_polling
        else _autre_offre(engine, GREENHOUSE)
    )
    _ouvrir(client, offre_id)
    avant = _apparitions(engine, offre_id), _apparitions(engine, autre)
    celle_ci = {"offre_id": autre, "entreprise": "Embrun", "titre": "Ingénieur ML"}

    assert _a_rattacher(client, GREENHOUSE)["deja_celle_de"] == celle_ci
    reponse = _rattacher(client, offre_id, GREENHOUSE)

    assert reponse.status_code == 409
    assert reponse.json()["deja_celle_de"] == celle_ci
    assert (_apparitions(engine, offre_id), _apparitions(engine, autre)) == avant
    assert _travaux(connecteur) == []


def test_une_page_deja_rattachee_a_l_offre_ne_l_est_pas_deux_fois(engine, client):
    offre_id = _offre(engine, LINKEDIN)
    assert _rattacher(client, offre_id, CARRIERE).status_code == 200

    reponse = _rattacher(client, offre_id, CARRIERE)

    assert reponse.status_code == 409
    assert reponse.json()["deja_celle_de"] is None
    assert len(_apparitions(engine, offre_id)) == 2


def test_une_page_sans_description_n_est_pas_rattachee(engine, client, connecteur):
    offre_id = _offre(engine, LINKEDIN)
    avant = _apparitions(engine, offre_id)

    reponse = _rattacher(client, offre_id, CARRIERE, json_ld=[], description="<div> </div>")

    assert reponse.status_code == 422
    assert "description" in reponse.json()["detail"]
    assert _apparitions(engine, offre_id) == avant
    assert _travaux(connecteur) == []


def test_rattacher_a_une_offre_inconnue_est_refuse(client):
    assert _rattacher(client, 999, CARRIERE).status_code == 404


def test_la_page_d_un_ats_au_nom_d_une_source_refusee_se_rattache(engine, client):
    offre_id = _offre(engine, LINKEDIN)

    reponse = _rattacher(client, offre_id, "https://linkedin.teamtailor.com/jobs/12-data")

    assert reponse.status_code == 200
