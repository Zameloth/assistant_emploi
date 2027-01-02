"""« Lire cette page » de bout en bout (#65) : l'API met l'ordre dans la file du `pilote`, qui lit
l'onglet actif (CDP factice) et passe les champs lus au worker ; le worker en tire les Questions
de formulaire (tri simulé), les ajoute à la Candidature et met leurs Réponses en file. L'état de
la lecture est dans la vue du formulaire.

Une vraie file procrastinate en mémoire, partagée par web, pilote et worker."""

import asyncio
import datetime as dt
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.db import get_engine, get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReelle, HorlogeReglable
from assistant_emploi.navigateur.factice import CdpFactice
from assistant_emploi.navigateur.pilote import construire_app as construire_app_du_pilote
from assistant_emploi.navigateur.port import ChampLu, PageLue
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.travaux import FILE_INTERACTIF, FILE_NAVIGATEUR, FILE_PAR_DEFAUT
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app as construire_app_du_worker
from assistant_emploi.worker.app import demarrer_worker

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 5, 10, tzinfo=PARIS))
URL = "https://candidature.example.com/pixelia/postuler"
PAGE = PageLue(
    url=URL,
    titre="Postuler chez Pixelia",
    champs=[
        ChampLu(balise="input", libelle="Prénom", autocomplete="given-name", document=URL),
        ChampLu(
            balise="textarea",
            libelle="Pourquoi Pixelia ?✱",
            aide="Maximum 500 caractères.",
            document=URL,
        ),
        ChampLu(balise="input", libelle="Employeur actuel", document=URL),
        ChampLu(balise="input", libelle="Parlez-nous d'un échec", document=URL),
    ],
)


class GenerateurNote:
    """Note les Questions dont la Réponse est demandée, sans rien rédiger."""

    def __init__(self) -> None:
        self.questions: list[int] = []

    async def repondre(self, question_id: int) -> None:
        self.questions.append(question_id)


class ProposeurNote:
    """Note les Questions à choix envoyées au modèle, sans rien proposer."""

    def __init__(self) -> None:
        self.appels: list[tuple[int, bool]] = []

    async def proposer(self, question_id: int, *, reprise_permise: bool = True) -> None:
        self.appels.append((question_id, reprise_permise))


class TrieurSimule:
    async def trier(self, champs):
        return [rang for rang, c in enumerate(champs) if "échec" in c.libelle]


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
            offre=OffreSuivie(intitule="Ingénieur data", entreprise="Pixelia", source="LinkedIn"),
            date=dt.date(2026, 12, 4),
        )
    )
    with Session(engine) as session, session.begin():
        inscrire_je_postule(session, dossier, offre_id=offre_id, moment=HORLOGE.maintenant())
    return dossier


def _faire_tourner(
    file_de_travaux: InMemoryConnector, cdp: CdpFactice, proposeur: ProposeurNote | None = None
) -> list[int]:
    """Le pilote consomme sa file, puis le worker la sienne ; renvoie les Questions dont la
    Réponse a été demandée (sans être rédigée)."""
    generateur = GenerateurNote()

    async def scenario():
        pilote = construire_app_du_pilote(file_de_travaux, cdp)
        async with pilote.open_async():
            await pilote.run_worker_async(
                queues=[FILE_NAVIGATEUR],
                wait=False,
                install_signal_handlers=False,
                listen_notify=False,
            )
        worker = construire_app_du_worker(
            file_de_travaux,
            Heartbeats(Mock(), HORLOGE),
            (),
            generateur_reponse=lambda: generateur,
            proposeur_de_choix=lambda: proposeur or ProposeurNote(),
            trieur=TrieurSimule,
        )
        async with worker.open_async():
            await demarrer_worker(
                worker, wait=False, install_signal_handlers=False, listen_notify=False
            )
            # Les Réponses mises en file par le tri, s'il a fini après la file `default`.
            await worker.run_worker_async(
                queues=[FILE_PAR_DEFAUT],
                wait=False,
                install_signal_handlers=False,
                listen_notify=False,
            )

    asyncio.run(scenario())
    return generateur.questions


def _travaux(file_de_travaux: InMemoryConnector) -> list[tuple[str, str]]:
    return [(j["task_name"], j["status"]) for j in file_de_travaux.jobs.values()]


def test_lire_cette_page_ajoute_les_questions_de_l_onglet_actif(client, dossier, file_de_travaux):
    reponse = client.post(f"/api/candidatures/{dossier}/questions/lecture")

    assert reponse.status_code == 202, reponse.text
    assert reponse.json()["etat"] == "demandee"
    assert (
        client.get(f"/api/candidatures/{dossier}/formulaire").json()["lecture_page"]["etat"]
        == "demandee"
    )

    reponses_demandees = _faire_tourner(file_de_travaux, CdpFactice(page=PAGE))

    formulaire = client.get(f"/api/candidatures/{dossier}/formulaire").json()
    assert [
        (q["question"], q["limite"], q["obligatoire"], q["origine"], q["statut"])
        for q in formulaire["questions"]
    ] == [
        ("Pourquoi Pixelia ?", 500, True, "page", "a_generer"),
        ("Parlez-nous d'un échec", None, False, "page", "a_generer"),
    ]
    lecture = formulaire["lecture_page"]
    assert (lecture["etat"], lecture["url"], lecture["questions_ajoutees"]) == ("lue", URL, 2)
    assert lecture["message"] is None
    assert reponses_demandees == [q["id"] for q in formulaire["questions"]]
    assert sorted(_travaux(file_de_travaux)) == [
        ("navigateur.lire_page", "succeeded"),
        ("redaction.questions_de_la_page", "succeeded"),
        ("redaction.repondre", "succeeded"),
        ("redaction.repondre", "succeeded"),
    ]


def test_les_questions_a_choix_de_la_page_recoivent_leur_choix_propose(
    client, dossier, file_de_travaux
):
    champs = [
        ChampLu(balise="choix", libelle=libelle, options=["Oui", "Non"], document=URL)
        for libelle in (
            "Êtes-vous autorisé à travailler en France ?",
            "Avez-vous déjà travaillé pour Pixelia ?",
        )
    ]
    client.post(f"/api/candidatures/{dossier}/questions/lecture")

    proposeur = ProposeurNote()
    reponses_demandees = _faire_tourner(
        file_de_travaux, CdpFactice(page=PAGE.model_copy(update={"champs": champs})), proposeur
    )

    formulaire = client.get(f"/api/candidatures/{dossier}/formulaire").json()
    assert reponses_demandees == [] and formulaire["questions"] == []
    autorise, deja = formulaire["questions_a_choix"]
    assert (autorise["options"], autorise["origine"]) == (["Oui", "Non"], "page")
    choix = autorise["proposition"]["choix"]
    assert (choix["option"], choix["source"], choix["doute"]) == ("Oui", "attentes", None)
    assert deja["proposition"]["choix"] is None and deja["proposition"]["message"]
    # Une règle couvre la première ; seule la seconde va au modèle (#131).
    assert proposeur.appels == [(deja["id"], True)]
    assert (autorise["en_cours"], deja["en_cours"]) == (False, True)
    lecture = formulaire["lecture_page"]
    assert (lecture["questions_trouvees"], lecture["questions_ajoutees"]) == (2, 2)
    assert lecture["message"] is None


def test_relire_la_meme_page_n_ajoute_aucune_question(client, dossier, file_de_travaux):
    for _ in range(2):
        client.post(f"/api/candidatures/{dossier}/questions/lecture")
        _faire_tourner(file_de_travaux, CdpFactice(page=PAGE))

    formulaire = client.get(f"/api/candidatures/{dossier}/formulaire").json()
    assert len(formulaire["questions"]) == 2
    assert formulaire["lecture_page"]["questions_ajoutees"] == 0
    assert formulaire["lecture_page"]["questions_trouvees"] == 2


def test_un_second_geste_pendant_l_attente_n_ajoute_pas_d_ordre(client, dossier, file_de_travaux):
    client.post(f"/api/candidatures/{dossier}/questions/lecture")
    client.post(f"/api/candidatures/{dossier}/questions/lecture")

    assert _travaux(file_de_travaux) == [("navigateur.lire_page", "todo")]


@pytest.mark.parametrize(
    ("cdp", "message"),
    [
        (CdpFactice(en_panne=True), "Le navigateur supervisé ne répond pas"),
        (CdpFactice(), "Aucune page web n'est ouverte dans le navigateur supervisé"),
    ],
)
def test_une_lecture_impossible_est_notee_dans_le_formulaire(
    client, dossier, file_de_travaux, cdp, message
):
    client.post(f"/api/candidatures/{dossier}/questions/lecture")

    _faire_tourner(file_de_travaux, cdp)

    lecture = client.get(f"/api/candidatures/{dossier}/formulaire").json()["lecture_page"]
    assert lecture["etat"] == "echec"
    assert lecture["message"].startswith(message)


def test_une_page_sans_question_le_dit(client, dossier, file_de_travaux):
    client.post(f"/api/candidatures/{dossier}/questions/lecture")

    _faire_tourner(file_de_travaux, CdpFactice(page=PAGE.model_copy(update={"champs": []})))

    lecture = client.get(f"/api/candidatures/{dossier}/formulaire").json()["lecture_page"]
    assert (lecture["etat"], lecture["questions_trouvees"]) == ("lue", 0)
    assert lecture["message"] == "Aucune Question de formulaire sur cette page."


def test_une_page_lue_par_l_extension_suit_le_meme_chemin_sans_le_pilote(
    client, dossier, file_de_travaux
):
    reponse = client.post(
        f"/api/candidatures/{dossier}/questions/page",
        json={
            "page": PAGE.model_dump(mode="json"),
            "repli": "Onglet actif lu : l'onglet de cette Candidature est fermé.",
            "cadres_ignores": ["boards.greenhouse.io"],
        },
    )

    assert reponse.status_code == 202, reponse.text
    assert reponse.json()["etat"] == "demandee"

    _faire_tourner(file_de_travaux, CdpFactice(en_panne=True))

    formulaire = client.get(f"/api/candidatures/{dossier}/formulaire").json()
    assert [(q["question"], q["origine"]) for q in formulaire["questions"]] == [
        ("Pourquoi Pixelia ?", "page"),
        ("Parlez-nous d'un échec", "page"),
    ]
    lecture = formulaire["lecture_page"]
    assert (lecture["etat"], lecture["url"], lecture["questions_ajoutees"]) == ("lue", URL, 2)
    assert lecture["repli"] == "Onglet actif lu : l'onglet de cette Candidature est fermé."
    assert lecture["cadres_ignores"] == ["boards.greenhouse.io"]
    assert "navigateur.lire_page" not in {nom for nom, _ in _travaux(file_de_travaux)}


def test_une_page_mal_formee_ou_sans_dossier_est_refusee(client, dossier, file_de_travaux):
    page = PAGE.model_dump(mode="json")

    malformee = client.post(
        f"/api/candidatures/{dossier}/questions/page", json={"page": {**page, "champs": [{}]}}
    )
    inconnue = client.post(
        "/api/candidatures/Inconnue_2026-12-01/questions/page", json={"page": page}
    )

    assert (malformee.status_code, inconnue.status_code) == (422, 404)
    assert _travaux(file_de_travaux) == []


def test_lire_la_page_d_une_candidature_sans_dossier_est_refuse(client):
    reponse = client.post("/api/candidatures/Inconnue_2026-12-01/questions/lecture")

    assert reponse.status_code == 404


@pytest.mark.parametrize(
    ("config", "attendu"),
    [
        ({"neko_url": "https://aspire.example.ts.net:8445"}, "https://aspire.example.ts.net:8445"),
        ({}, None),
    ],
)
def test_l_adresse_du_navigateur_supervise_est_donnee_a_l_ecran_partage(creer_app, config, attendu):
    from fastapi.testclient import TestClient

    app = creer_app(auth_mode="dev", **config)

    reponse = TestClient(app).get("/api/navigateur")

    assert reponse.status_code == 200
    assert reponse.json() == {"url": attendu, "origines_extension": []}


def test_la_spa_recoit_les_origines_de_l_extension_a_qui_parler(creer_app):
    from fastapi.testclient import TestClient

    origine = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
    app = creer_app(auth_mode="dev", origines_extension=origine)

    reponse = TestClient(app).get("/api/navigateur")

    assert reponse.json()["origines_extension"] == [origine]


def test_le_tri_de_la_page_n_attend_pas_un_long_travail_de_la_file_par_defaut():
    """L'utilisateur attend devant l'écran : la file `interactif` a sa propre boucle dans le
    worker."""
    app = construire_app_du_worker(InMemoryConnector(), Heartbeats(Mock(), HorlogeReelle()), ())
    trie = asyncio.Event()

    @app.task(name="test.long")
    async def long() -> None:
        await asyncio.wait_for(trie.wait(), timeout=2)

    @app.task(name="test.tri", queue=FILE_INTERACTIF)
    async def tri() -> None:
        trie.set()

    async def scenario() -> dict[str, str]:
        async with app.open_async():
            await long.defer_async()
            await tri.defer_async()
            await demarrer_worker(
                app, wait=False, install_signal_handlers=False, listen_notify=False
            )
            return {j.task_name: j.status for j in await app.job_manager.list_jobs_async()}

    assert asyncio.run(scenario()) == {"test.long": "succeeded", "test.tri": "succeeded"}
