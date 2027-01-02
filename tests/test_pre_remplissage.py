"""« Pré-remplir » de bout en bout (#95) : l'API emporte les valeurs du Dossier dans l'ordre du
`pilote`, qui remplit l'onglet de la Candidature ou l'onglet actif (CDP factice) et passe l'état
des champs au worker ; le formulaire le montre à la PWA.

Une vraie file procrastinate en mémoire, partagée par web, pilote et worker."""

import asyncio
import datetime as dt
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.port import QuestionAts
from assistant_emploi.db import get_engine, get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.navigateur.factice import CdpFactice
from assistant_emploi.navigateur.pilote import construire_app as construire_app_du_pilote
from assistant_emploi.navigateur.port import PageLue
from assistant_emploi.navigateur.pre_remplissage import ChampPreRempli
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.redaction.formulaire import ajouter_questions
from assistant_emploi.redaction.models import QuestionEnBase
from assistant_emploi.travaux import FILE_NAVIGATEUR
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app as construire_app_du_worker
from assistant_emploi.worker.app import demarrer_worker

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 5, 10, tzinfo=PARIS))
URL = "https://job-boards.greenhouse.io/pixelia/jobs/4000001"
PAGE = PageLue(url=URL, titre="Job Application for Ingénieur data at Pixelia", champs=[])
CHAMPS = [
    ChampPreRempli(index=0, libelle="First Name", etat="rempli"),
    ChampPreRempli(index=5, libelle="Pourquoi Pixelia ?", etat="a_verifier"),
    ChampPreRempli(index=6, libelle="Country", etat="obligatoire_non_rempli"),
]


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def file_de_travaux() -> InMemoryConnector:
    return InMemoryConnector()


@pytest.fixture
def client(engine, client_web, depot, file_de_travaux, monkeypatch):
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: HORLOGE)
    get_engine.cache_clear()
    client = client_web(depot=depot, horloge=HORLOGE, job_queue=App(connector=file_de_travaux))

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    yield client
    get_engine.cache_clear()


@pytest.fixture
def dossier(engine, depot, evaluer) -> str:
    offre_id = evaluer("Pixelia")
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule="Ingénieur data", entreprise="Pixelia", source="LinkedIn", url=URL
            ),
            date=dt.date(2026, 12, 4),
        )
    )
    with Session(engine) as session, session.begin():
        inscrire_je_postule(session, dossier, offre_id=offre_id, moment=HORLOGE.maintenant())
    return dossier


def _faire_tourner(file_de_travaux: InMemoryConnector, cdp: CdpFactice) -> None:
    async def scenario():
        pilote = construire_app_du_pilote(file_de_travaux, cdp)
        async with pilote.open_async():
            await pilote.run_worker_async(
                queues=[FILE_NAVIGATEUR],
                wait=False,
                install_signal_handlers=False,
                listen_notify=False,
            )
        worker = construire_app_du_worker(file_de_travaux, Heartbeats(Mock(), HORLOGE), ())
        async with worker.open_async():
            await demarrer_worker(
                worker, wait=False, install_signal_handlers=False, listen_notify=False
            )

    asyncio.run(scenario())


def _pre_remplissage(client, dossier) -> dict:
    return client.get(f"/api/candidatures/{dossier}/formulaire").json()["pre_remplissage"]


def test_pre_remplir_remplit_l_onglet_et_montre_l_etat_des_champs(client, dossier, file_de_travaux):
    reponse = client.post(f"/api/candidatures/{dossier}/pre-remplissage")

    assert reponse.status_code == 202, reponse.text
    assert reponse.json()["etat"] == "demande"
    assert _pre_remplissage(client, dossier)["etat"] == "demande"

    cdp = CdpFactice(page=PAGE, pre_remplissage=CHAMPS)
    _faire_tourner(file_de_travaux, cdp)

    etat = _pre_remplissage(client, dossier)
    assert (etat["etat"], etat["url"], etat["ats"], etat["message"]) == (
        "fait",
        URL,
        "greenhouse",
        None,
    )
    assert [(c["libelle"], c["etat"]) for c in etat["champs"]] == [
        ("First Name", "rempli"),
        ("Pourquoi Pixelia ?", "a_verifier"),
        ("Country", "obligatoire_non_rempli"),
    ]
    assert sorted((j["task_name"], j["status"]) for j in file_de_travaux.jobs.values()) == [
        ("navigateur.pre_remplir", "succeeded"),
        ("redaction.pre_remplissage_fait", "succeeded"),
    ]


def test_l_ordre_emporte_les_champs_usuels_les_pretentions_les_reponses_et_les_pdf(
    client, dossier, file_de_travaux, engine, tmp_path
):
    candidature = tmp_path / "depot" / "clone" / "Candidatures" / dossier
    (candidature / "CV Camille Persona.pdf").write_bytes(b"%PDF-1.4\n")
    (candidature / "Lettre de motivation Camille Persona.pdf").write_bytes(b"%PDF-1.4\n")
    with Session(engine) as session, session.begin():
        ajouter_questions(
            session,
            dossier,
            "greenhouse",
            [
                QuestionAts(question="Pourquoi Pixelia ?", cle="greenhouse:question_7"),
                QuestionAts(question="Un échec ?"),
                QuestionAts(question="Pas encore rédigée ?"),
            ],
            moment=HORLOGE.maintenant(),
        )
        questions = session.scalars(select(QuestionEnBase).order_by(QuestionEnBase.id)).all()
        for question, statut, texte in zip(
            questions,
            ["validee", "generee", "a_generer"],
            ["Pour vos produits.", "Un pipeline trop lent.", None],
            strict=True,
        ):
            question.statut, question.reponse = statut, texte

    client.post(f"/api/candidatures/{dossier}/pre-remplissage")
    cdp = CdpFactice(page=PAGE)
    _faire_tourner(file_de_travaux, cdp)

    [(onglet, valeurs)] = cdp.pre_remplissages
    assert onglet is None
    formulaire = client.get(f"/api/candidatures/{dossier}/formulaire").json()
    usuels = formulaire["champs_usuels"]
    assert (valeurs.prenom, valeurs.nom, valeurs.email, valeurs.linkedin) == (
        usuels["prenom"],
        usuels["nom"],
        usuels["email"],
        usuels["linkedin"],
    )
    assert valeurs.pretentions == formulaire["pretentions"]["retenues"]
    assert [(r.question, r.cle_ats, r.texte, r.validee) for r in valeurs.reponses] == [
        ("Pourquoi Pixelia ?", "greenhouse:question_7", "Pour vos produits.", True),
        ("Un échec ?", None, "Un pipeline trop lent.", False),
    ]
    assert valeurs.cv == f"/home/neko/Candidatures/{dossier}/CV Camille Persona.pdf"
    assert valeurs.lettre == (
        f"/home/neko/Candidatures/{dossier}/Lettre de motivation Camille Persona.pdf"
    )


def test_l_onglet_de_la_candidature_est_pre_rempli_meme_s_il_n_est_pas_devant(
    client, dossier, file_de_travaux
):
    cdp = CdpFactice(page=PAGE)
    client.post(f"/api/candidatures/{dossier}/envoi/navigateur")
    _faire_tourner(file_de_travaux, cdp)
    cdp.afficher_a_la_main(PageLue(url="https://pixelia.example/blog", titre="", champs=[]))

    client.post(f"/api/candidatures/{dossier}/pre-remplissage")
    _faire_tourner(file_de_travaux, cdp)

    assert [onglet for onglet, _ in cdp.pre_remplissages] == ["onglet-1"]


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("https://www.linkedin.com/jobs/view/4000000001/", "Pas de pré-remplissage sur LinkedIn"),
        ("https://fr.indeed.com/viewjob?jk=1", "Pas de pré-remplissage sur Indeed"),
        ("https://www.hellowork.com/fr-fr/emplois/1.html", "Pas de pré-remplissage sur HelloWork"),
        ("https://pixelia.example/postuler", "Le pré-remplissage ne connaît pas encore"),
    ],
)
def test_un_refus_est_note_avec_son_message(client, dossier, file_de_travaux, url, message):
    client.post(f"/api/candidatures/{dossier}/pre-remplissage")

    cdp = CdpFactice(page=PageLue(url=url, titre="", champs=[]))
    _faire_tourner(file_de_travaux, cdp)

    etat = _pre_remplissage(client, dossier)
    assert etat["etat"] == "echec"
    assert etat["message"].startswith(message)
    assert "vue Envoi" in etat["message"]
    assert cdp.pre_remplissages == []


@pytest.mark.parametrize(
    ("cdp", "message"),
    [
        (CdpFactice(en_panne=True), "Le navigateur supervisé ne répond pas"),
        (CdpFactice(), "Aucune page web n'est ouverte dans le navigateur supervisé"),
    ],
)
def test_un_pre_remplissage_impossible_est_note(client, dossier, file_de_travaux, cdp, message):
    client.post(f"/api/candidatures/{dossier}/pre-remplissage")

    _faire_tourner(file_de_travaux, cdp)

    etat = _pre_remplissage(client, dossier)
    assert etat["etat"] == "echec"
    assert etat["message"].startswith(message)


def test_un_second_geste_pendant_l_attente_n_ajoute_pas_d_ordre(client, dossier, file_de_travaux):
    client.post(f"/api/candidatures/{dossier}/pre-remplissage")
    client.post(f"/api/candidatures/{dossier}/pre-remplissage")

    assert [(j["task_name"], j["status"]) for j in file_de_travaux.jobs.values()] == [
        ("navigateur.pre_remplir", "todo")
    ]


def test_pre_remplir_une_candidature_sans_dossier_est_refuse(client):
    assert client.post("/api/candidatures/Inconnue_2026-12-01/pre-remplissage").status_code == 404


CHAMPS_DE_LA_PAGE = [
    {"index": 0, "sorte": "texte", "identifiant": "first_name", "libelle": "First Name"},
    {"index": 1, "sorte": "texte", "identifiant": "last_name", "libelle": "Last Name"},
    {"index": 2, "sorte": "fichier", "identifiant": "resume", "libelle": "Resume/CV"},
    {
        "index": 3,
        "sorte": "choix",
        "identifiant": "country",
        "libelle": "Country",
        "obligatoire": True,
    },
]


def _champs(**remplis: bool) -> list[dict]:
    return [{**c, "rempli": remplis.get(c["identifiant"], False)} for c in CHAMPS_DE_LA_PAGE]


def test_l_extension_recoit_le_plan_puis_l_app_note_le_bilan_sans_le_pilote(
    client, dossier, file_de_travaux, tmp_path
):
    candidature = tmp_path / "depot" / "clone" / "Candidatures" / dossier
    (candidature / "CV Camille Persona.pdf").write_bytes(b"%PDF-1.4\n")
    chemin = f"/api/candidatures/{dossier}/pre-remplissage"
    avant = _champs(last_name=True)
    cadre = {"page": "https://pixelia.example/postuler", "cadre": URL, "avant": avant}

    plan = client.post(f"{chemin}/fichiers", json=cadre)

    assert plan.status_code == 200, plan.text
    assert plan.json()["fichiers"] == [
        {"index": 2, "cle": "resume", "document": "cv", "nom": "CV Camille Persona.pdf"}
    ]
    assert plan.json()["attente"] > 0

    # L'analyse du CV a rempli le prénom : la valeur du Dossier passe après. Le nom, saisi par
    # l'utilisateur, n'est pas touché.
    champs = _champs(first_name=True, last_name=True, resume=True)
    consignes = client.post(f"{chemin}/consignes", json={**cadre, "champs": champs})

    assert consignes.status_code == 200, consignes.text
    prenom = client.get(f"/api/candidatures/{dossier}/formulaire").json()["champs_usuels"]["prenom"]
    assert consignes.json() == [
        {"index": 0, "cle": "first_name", "valeur": prenom, "etat": "rempli"}
    ]
    assert _pre_remplissage(client, dossier) is None

    bilan = client.post(
        f"{chemin}/bilan",
        json={
            **cadre,
            "apres": champs,
            "fichiers": plan.json()["fichiers"],
            "consignes": consignes.json(),
            "repli": "Onglet actif rempli : l'onglet de cette Candidature est fermé.",
        },
    )

    assert bilan.status_code == 200, bilan.text
    etat = _pre_remplissage(client, dossier)
    assert bilan.json() == etat
    assert (etat["etat"], etat["url"], etat["ats"], etat["repli"]) == (
        "fait",
        "https://pixelia.example/postuler",
        "greenhouse",
        "Onglet actif rempli : l'onglet de cette Candidature est fermé.",
    )
    assert [(c["index"], c["etat"]) for c in etat["champs"]] == [
        (0, "rempli"),
        (1, "deja_saisi"),
        (2, "rempli"),
        (3, "obligatoire_non_rempli"),
    ]
    assert file_de_travaux.jobs == {}


@pytest.mark.parametrize(
    ("page", "cadre", "message"),
    [
        (
            "https://www.linkedin.com/jobs/view/4000000001/",
            URL,
            "Pas de pré-remplissage sur LinkedIn",
        ),
        (
            "https://jobs.smartrecruiters.com/pixelia/1",
            None,
            "Le pré-remplissage ne connaît pas encore",
        ),
    ],
)
def test_aucun_plan_pour_l_extension_hors_de_la_liste_blanche(
    client, dossier, page, cadre, message
):
    corps = {"page": page, "cadre": cadre or page, "avant": _champs()}
    suites = {
        "fichiers": {},
        "consignes": {"champs": _champs()},
        "bilan": {"apres": _champs(), "fichiers": [], "consignes": []},
    }

    for etape, suite in suites.items():
        reponse = client.post(
            f"/api/candidatures/{dossier}/pre-remplissage/{etape}", json={**corps, **suite}
        )
        assert reponse.status_code == 409, etape
        assert reponse.json()["detail"].startswith(message)
    assert _pre_remplissage(client, dossier) is None


def test_aucun_plan_pour_l_extension_sans_dossier(client):
    reponse = client.post(
        "/api/candidatures/Inconnue_2026-12-01/pre-remplissage/fichiers",
        json={"page": URL, "cadre": URL, "avant": []},
    )

    assert reponse.status_code == 404
