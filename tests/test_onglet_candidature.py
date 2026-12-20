"""L'onglet de la Candidature (#118) : « Ouvrir dans le navigateur supervisé » le crée pour elle,
« Lire cette page » lit celui-là plutôt que l'onglet affiché, et la Candidature envoyée ou
abandonnée le referme.

Une vraie file procrastinate en mémoire, partagée par web, pilote et worker ; un CDP factice."""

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
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.navigateur.factice import CdpFactice
from assistant_emploi.navigateur.pilote import construire_app as construire_app_du_pilote
from assistant_emploi.navigateur.port import ChampLu, PageLue
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.travaux import FILE_NAVIGATEUR, FILE_PAR_DEFAUT
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app as construire_app_du_worker
from assistant_emploi.worker.app import demarrer_worker

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 5, 10, tzinfo=PARIS))
URL_PIXELIA = "https://candidature.example.com/pixelia/postuler"
URL_NOVA = "https://candidature.example.com/nova/postuler"
URL_A_LA_MAIN = "https://www.example.com/blog"


def _page(url: str, question: str) -> PageLue:
    return PageLue(
        url=url,
        titre=f"Postuler : {url}",
        champs=[ChampLu(balise="textarea", libelle=question, document=url)],
    )


PAGES = {
    URL_PIXELIA: _page(URL_PIXELIA, "Pourquoi Pixelia ?"),
    URL_NOVA: _page(URL_NOVA, "Pourquoi Nova ?"),
}
PAGE_A_LA_MAIN = _page(URL_A_LA_MAIN, "Votre commentaire")


class GenerateurNote:
    async def repondre(self, question_id: int) -> None:
        pass


class TrieurSimule:
    async def trier(self, champs):
        return []


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def file_de_travaux() -> InMemoryConnector:
    return InMemoryConnector()


@pytest.fixture
def client(engine, client_web, depot, file_de_travaux, monkeypatch):
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: HORLOGE)
    monkeypatch.setattr(processus, "depot_du_processus", lambda: depot)
    get_engine.cache_clear()
    client = client_web(depot=depot, horloge=HORLOGE, job_queue=App(connector=file_de_travaux))

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    yield client
    get_engine.cache_clear()


@pytest.fixture
def candidature(engine, depot, evaluer):
    """Fabrique une Candidature « en préparation » dont l'Offre a un lien."""

    def _candidature(entreprise: str, url: str) -> str:
        offre_id = evaluer(entreprise)
        dossier = depot.creer_candidature(
            NouvelleCandidature(
                offre=OffreSuivie(
                    intitule="Ingénieur data", entreprise=entreprise, url=url, source="LinkedIn"
                ),
                date=dt.date(2026, 12, 4),
            )
        )
        with Session(engine) as session, session.begin():
            inscrire_je_postule(session, dossier, offre_id=offre_id, moment=HORLOGE.maintenant())
        return dossier

    return _candidature


def _faire_tourner(
    file_de_travaux: InMemoryConnector, cdp: CdpFactice, *, worker: bool = True
) -> None:
    """Un nouveau pilote consomme sa file (comme après un redémarrage), puis le worker la
    sienne (sauf `worker=False`)."""

    async def scenario():
        pilote = construire_app_du_pilote(file_de_travaux, cdp)
        async with pilote.open_async():
            await pilote.run_worker_async(
                queues=[FILE_NAVIGATEUR],
                wait=False,
                install_signal_handlers=False,
                listen_notify=False,
            )
        if not worker:
            return
        worker_ = construire_app_du_worker(
            file_de_travaux,
            Heartbeats(Mock(), HORLOGE),
            (),
            generateur_reponse=GenerateurNote,
            trieur=TrieurSimule,
        )
        async with worker_.open_async():
            await demarrer_worker(
                worker_, wait=False, install_signal_handlers=False, listen_notify=False
            )
            await worker_.run_worker_async(
                queues=[FILE_PAR_DEFAUT],
                wait=False,
                install_signal_handlers=False,
                listen_notify=False,
            )

    asyncio.run(scenario())


def _ouvrir(client, file_de_travaux, cdp, dossier: str) -> None:
    assert client.post(f"/api/candidatures/{dossier}/envoi/navigateur").status_code == 202
    _faire_tourner(file_de_travaux, cdp)


def _lire(client, file_de_travaux, cdp, dossier: str) -> dict:
    reponse = client.post(f"/api/candidatures/{dossier}/questions/lecture")
    assert reponse.status_code == 202, reponse.text
    _faire_tourner(file_de_travaux, cdp)
    formulaire = client.get(f"/api/candidatures/{dossier}/formulaire").json()
    return formulaire


def test_lire_cette_page_lit_l_onglet_de_la_candidature_pas_l_onglet_affiche(
    client, candidature, file_de_travaux
):
    pixelia = candidature("Pixelia", URL_PIXELIA)
    nova = candidature("Nova", URL_NOVA)
    cdp = CdpFactice(pages=PAGES)
    _ouvrir(client, file_de_travaux, cdp, pixelia)
    _ouvrir(client, file_de_travaux, cdp, nova)  # l'onglet de Nova est maintenant affiché

    formulaire = _lire(client, file_de_travaux, cdp, pixelia)

    assert formulaire["lecture_page"]["url"] == URL_PIXELIA
    assert formulaire["lecture_page"]["repli"] is None
    assert [q["question"] for q in formulaire["questions"]] == ["Pourquoi Pixelia ?"]


def test_l_onglet_ferme_par_theo_fait_lire_l_onglet_actif_et_le_dit(
    client, candidature, file_de_travaux
):
    pixelia = candidature("Pixelia", URL_PIXELIA)
    cdp = CdpFactice(pages=PAGES)
    _ouvrir(client, file_de_travaux, cdp, pixelia)
    cdp.fermer_a_la_main("onglet-1")
    cdp.afficher_a_la_main(PAGE_A_LA_MAIN)

    lecture = _lire(client, file_de_travaux, cdp, pixelia)["lecture_page"]

    assert (lecture["etat"], lecture["url"]) == ("lue", URL_A_LA_MAIN)
    assert lecture["repli"] == "Onglet actif lu : l'onglet de cette Candidature est fermé."


def test_sans_onglet_ouvert_par_l_app_l_onglet_actif_est_lu_et_c_est_dit(
    client, candidature, file_de_travaux
):
    pixelia = candidature("Pixelia", URL_PIXELIA)

    lecture = _lire(client, file_de_travaux, CdpFactice(page=PAGE_A_LA_MAIN), pixelia)[
        "lecture_page"
    ]

    assert (lecture["etat"], lecture["url"]) == ("lue", URL_A_LA_MAIN)
    assert lecture["repli"] == (
        "Onglet actif lu : aucun onglet n'a été ouvert pour cette Candidature."
    )


def _travaux(file_de_travaux: InMemoryConnector, nom: str) -> list[str]:
    return [j["status"] for j in file_de_travaux.jobs.values() if j["task_name"] == nom]


def test_abandonner_la_candidature_ferme_son_onglet_et_aucun_autre(
    client, candidature, file_de_travaux
):
    pixelia = candidature("Pixelia", URL_PIXELIA)
    nova = candidature("Nova", URL_NOVA)
    cdp = CdpFactice(page=PAGE_A_LA_MAIN, pages=PAGES)
    _ouvrir(client, file_de_travaux, cdp, pixelia)
    _ouvrir(client, file_de_travaux, cdp, nova)

    assert client.post(f"/api/candidatures/{pixelia}/abandon").status_code == 204
    _faire_tourner(file_de_travaux, cdp)

    assert cdp.fermes == ["onglet-1"]
    assert cdp.ouverts == {"onglet-2": URL_NOVA}
    assert _travaux(file_de_travaux, "navigateur.fermer_onglet") == ["succeeded"]


def test_un_onglet_deja_ferme_par_theo_n_est_pas_une_erreur(client, candidature, file_de_travaux):
    pixelia = candidature("Pixelia", URL_PIXELIA)
    cdp = CdpFactice(pages=PAGES)
    _ouvrir(client, file_de_travaux, cdp, pixelia)
    cdp.fermer_a_la_main("onglet-1")

    assert client.post(f"/api/candidatures/{pixelia}/abandon").status_code == 204
    _faire_tourner(file_de_travaux, cdp)

    assert _travaux(file_de_travaux, "navigateur.fermer_onglet") == ["succeeded"]


def test_une_candidature_sans_onglet_abandonnee_ne_ferme_rien(client, candidature, file_de_travaux):
    pixelia = candidature("Pixelia", URL_PIXELIA)

    assert client.post(f"/api/candidatures/{pixelia}/abandon").status_code == 204

    assert _travaux(file_de_travaux, "navigateur.fermer_onglet") == []


def test_je_l_ai_envoye_ferme_l_onglet_de_la_candidature(client, engine, evaluer, file_de_travaux):
    atelier = "Atelier-Quantique_2026-11-03"  # « prête » dans le persona, Offre chez Lever
    with Session(engine) as session, session.begin():
        inscrire_je_postule(
            session, atelier, offre_id=evaluer("Atelier Quantique"), moment=HORLOGE.maintenant()
        )
    cdp = CdpFactice()
    _ouvrir(client, file_de_travaux, cdp, atelier)

    reponse = client.post(f"/api/candidatures/{atelier}/envoi", json={"source": "Lever"})
    assert reponse.status_code == 204, reponse.text
    _faire_tourner(file_de_travaux, cdp)

    assert cdp.fermes == ["onglet-1"]
    assert cdp.ouverts == {}


def test_un_onglet_retenu_apres_l_abandon_de_la_candidature_est_ferme(
    client, candidature, file_de_travaux
):
    """Le worker retient l'onglet après coup : abandonnée entre-temps, la Candidature n'a plus
    d'onglet à garder."""
    pixelia = candidature("Pixelia", URL_PIXELIA)
    cdp = CdpFactice(pages=PAGES)
    assert client.post(f"/api/candidatures/{pixelia}/envoi/navigateur").status_code == 202
    _faire_tourner(file_de_travaux, cdp, worker=False)  # l'onglet est ouvert, pas encore retenu

    assert client.post(f"/api/candidatures/{pixelia}/abandon").status_code == 204
    _faire_tourner(file_de_travaux, cdp)  # le worker retient l'onglet…
    _faire_tourner(file_de_travaux, cdp)  # … et le pilote le ferme

    assert cdp.fermes == ["onglet-1"]


def test_l_onglet_de_la_candidature_hors_du_web_n_est_pas_remplace_par_l_onglet_actif(
    client, candidature, file_de_travaux
):
    pixelia = candidature("Pixelia", URL_PIXELIA)
    nova = candidature("Nova", URL_NOVA)
    cdp = CdpFactice(pages=PAGES)
    _ouvrir(client, file_de_travaux, cdp, pixelia)
    _ouvrir(client, file_de_travaux, cdp, nova)
    cdp.naviguer_a_la_main("onglet-1", "about:blank")

    lecture = _lire(client, file_de_travaux, cdp, pixelia)["lecture_page"]

    assert lecture["etat"] == "echec"
    assert lecture["message"] == "L'onglet de cette Candidature n'affiche pas de page web."


def test_rouvrir_une_candidature_dont_l_onglet_est_ouvert_le_remet_devant_sans_en_creer(
    client, candidature, file_de_travaux
):
    pixelia = candidature("Pixelia", URL_PIXELIA)
    nova = candidature("Nova", URL_NOVA)
    cdp = CdpFactice(pages=PAGES)
    _ouvrir(client, file_de_travaux, cdp, pixelia)
    _ouvrir(client, file_de_travaux, cdp, nova)

    _ouvrir(client, file_de_travaux, cdp, pixelia)

    assert cdp.onglets == [URL_PIXELIA, URL_NOVA]
    assert cdp.affiche == "onglet-1"


def test_rouvrir_une_candidature_dont_l_onglet_a_ete_ferme_en_ouvre_un_nouveau_et_le_suit(
    client, candidature, file_de_travaux
):
    pixelia = candidature("Pixelia", URL_PIXELIA)
    cdp = CdpFactice(pages=PAGES)
    _ouvrir(client, file_de_travaux, cdp, pixelia)
    cdp.fermer_a_la_main("onglet-1")

    _ouvrir(client, file_de_travaux, cdp, pixelia)
    cdp.afficher_a_la_main(PAGE_A_LA_MAIN)
    lecture = _lire(client, file_de_travaux, cdp, pixelia)["lecture_page"]

    assert cdp.onglets == [URL_PIXELIA, URL_PIXELIA]
    assert (lecture["url"], lecture["repli"]) == (URL_PIXELIA, None)


def test_lire_juste_apres_ouvrir_attend_l_onglet_de_la_candidature(
    client, candidature, file_de_travaux
):
    """Lue avant que le worker ait retenu l'onglet : le pilote, qui prend ses ordres dans
    l'ordre, l'a ouvert juste avant et le lit."""
    pixelia = candidature("Pixelia", URL_PIXELIA)
    cdp = CdpFactice(pages=PAGES)
    assert client.post(f"/api/candidatures/{pixelia}/envoi/navigateur").status_code == 202
    cdp.afficher_a_la_main(PAGE_A_LA_MAIN)  # sans effet : l'onglet n'est pas encore ouvert

    formulaire = _lire(client, file_de_travaux, cdp, pixelia)

    assert (formulaire["lecture_page"]["url"], formulaire["lecture_page"]["repli"]) == (
        URL_PIXELIA,
        None,
    )
