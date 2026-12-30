"""« Fusionner » (#153) : le même poste sous deux Offres canoniques, celle d'une Source
généraliste disparaît dans celle de l'entreprise. Les seams : `/api/offres/{id}/fusion`
(aperçu et fusion), le travail d'Adéquation du worker, et la reconstruction du cache des
Candidatures.

Les clés étrangères sont vérifiées, comme sur PostgreSQL : une référence laissée vers l'Offre
absorbée fait échouer le test."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.factice import evaluer_offre_fictive
from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import PipelineAdequation
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.models import Label, OffreGolden
from assistant_emploi.horloge import PARIS, HorlogeReglable, en_utc
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.models import PresentationOffre
from assistant_emploi.redaction.dossier import lire_dossier
from assistant_emploi.suivi.cache import lire_candidature, reconstruire_cache
from assistant_emploi.suivi.models import OffreTriee
from assistant_emploi.travaux import mettre_en_file_adequation
from assistant_emploi.worker import processus
from assistant_emploi.worker.app import construire_app

LE_30 = datetime(2026, 12, 30, 9, 0, tzinfo=PARIS)
VUE_LE = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
LINKEDIN = "https://www.linkedin.com/jobs/view/4000000001/"
GREENHOUSE = "https://boards.greenhouse.io/pixelia/jobs/4000001"
CARRIERE = "https://carrieres.example.com/offres/7"
TOT = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
TARD = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)


@pytest.fixture
def engine(engine):
    @event.listens_for(engine, "connect")
    def verifier_les_cles_etrangeres(connexion, _):
        connexion.execute("PRAGMA foreign_keys=ON")

    return engine


@pytest.fixture
def connecteur():
    return InMemoryConnector()


@pytest.fixture
def depot(persona, tmp_path):
    return depot_factice(persona, tmp_path / "depot")


@pytest.fixture
def client(engine, client_web, connecteur, depot) -> TestClient:
    client = client_web(
        job_queue=App(connector=connecteur), depot=depot, horloge=HorlogeReglable(LE_30)
    )

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    # Une erreur du serveur est une réponse 500, comme pour le panneau.
    return TestClient(client.app, headers=client.headers, raise_server_exceptions=False)


@pytest.fixture
def offre(engine):
    """Enregistre une Offre, évaluée sauf `evaluee=False` ; renvoie son identifiant."""

    def _offre(entreprise: str, url: str, *, evaluee=True, **champs) -> int:
        with Session(engine) as session, session.begin():
            if evaluee:
                return evaluer_offre_fictive(session, entreprise, url=url, **champs)
            champs = {"titre": "Ingénieur data", "vue_le": VUE_LE} | champs
            return enregistrer_offre(session, entreprise=entreprise, url=url, **champs).offre.id

    return _offre


@pytest.fixture
def doublon(offre) -> tuple[int, int]:
    """L'Offre d'une Source généraliste (A, absorbée) et celle de l'entreprise (B, gardée)."""
    return offre("Pixelia via Lumen", LINKEDIN), offre("Pixelia", GREENHOUSE)


def _fusionner(client, a, b):
    return client.post(f"/api/offres/{b}/fusion", json={"absorbee": a})


def _apercu(client, a, b):
    return client.get(f"/api/offres/{b}/fusion", params={"absorbee": a})


def _ajouter(engine, *lignes):
    with Session(engine) as session, session.begin():
        session.add_all(lignes)


def _travaux(connecteur) -> list[dict]:
    return [t["args"] for t in connecteur.jobs.values()]


def _adequations(engine) -> list[tuple[int, int]]:
    with Session(engine) as session:
        return [tuple(x) for x in session.execute(select(Adequation.offre_id, Adequation.id))]


def _tout(engine) -> dict[str, list]:
    """Tout le contenu de la base."""
    with engine.connect() as connexion:
        return {
            table.name: [tuple(x) for x in connexion.execute(select(table))]
            for table in OffreCanonique.metadata.sorted_tables
        }


def test_les_apparitions_passent_sur_l_offre_gardee_qui_garde_son_adequation(
    engine, client, connecteur, doublon
):
    a, b = doublon
    [adequation_de_b] = [i for offre_id, i in _adequations(engine) if offre_id == b]

    reponse = _fusionner(client, a, b)

    assert reponse.status_code == 200
    assert reponse.json() == {"offre_id": b, "adequation_en_file": False}
    assert _adequations(engine) == [(b, adequation_de_b)]
    assert _travaux(connecteur) == []
    with Session(engine) as session:
        assert session.get(OffreCanonique, a) is None
        assert set(session.get_one(OffreCanonique, b).urls) == {LINKEDIN, GREENHOUSE}
    assert client.get(f"/api/offres/{a}").status_code == 404


@pytest.mark.parametrize("etape", [None, "pre_tri_fait"])
def test_sans_adequation_terminee_l_offre_gardee_est_mise_en_file_sans_notification(
    engine, client, connecteur, offre, etape
):
    a = offre("Pixelia via Lumen", LINKEDIN)
    b = offre("Pixelia", GREENHOUSE, **({"etape": etape} if etape else {"evaluee": False}))

    assert _fusionner(client, a, b).json() == {"offre_id": b, "adequation_en_file": True}

    assert _travaux(connecteur) == [{"offre_id": b, "reevaluer": True}]
    assert {offre_id for offre_id, _ in _adequations(engine)} <= {b}


def test_une_offre_ecartee_du_pre_tri_ne_l_est_plus_une_fois_gardee(engine, client, offre):
    """Sinon le rattrapage ne reprendrait pas son Adéquation si la mise en file se perdait."""
    a = offre("Pixelia via Lumen", LINKEDIN)
    b = offre("Pixelia", GREENHOUSE, evaluee=False)
    with Session(engine) as session, session.begin():
        session.get_one(OffreCanonique, b).ecartee_du_pre_tri = "publiée avant le premier passage"

    assert _fusionner(client, a, b).status_code == 200

    with Session(engine) as session:
        assert session.get_one(OffreCanonique, b).ecartee_du_pre_tri is None


@pytest.mark.parametrize(
    ("de_a", "de_b", "gardee"),
    [
        (("ecartee", TOT), None, "ecartee"),
        (None, ("ecartee", TOT), "ecartee"),
        (("ecartee", TARD), ("plus_tard", TOT), "ecartee"),
        (("ecartee", TOT), ("plus_tard", TARD), "plus_tard"),
        (("ignoree", TARD), ("plus_tard", TOT), "plus_tard"),
        (("ecartee", TOT), ("ignoree", TARD), "ecartee"),
        (("ignoree", TOT), None, "ignoree"),
        (None, None, None),
    ],
)
def test_la_decision_la_plus_recente_de_l_utilisateur_est_annoncee_puis_gardee(
    engine, client, doublon, de_a, de_b, gardee
):
    a, b = doublon
    _ajouter(
        engine,
        *(
            OffreTriee(offre_id=offre_id, decision=choix[0], decidee_le=choix[1])
            for offre_id, choix in ((a, de_a), (b, de_b))
            if choix
        ),
    )

    assert _apercu(client, a, b).json()["decision"] == gardee
    assert _fusionner(client, a, b).status_code == 200

    assert client.get(f"/api/offres/{b}").json()["decision"] == gardee


@pytest.mark.parametrize(
    ("de_a", "de_b", "gardee"),
    [
        (("no_go", TOT), None, "no_go"),
        (None, ("go", TOT), "go"),
        (("no_go", TARD), ("go", TOT), "no_go"),
        (("no_go", TOT), ("go", TARD), "go"),
    ],
)
def test_le_label_le_plus_recent_est_garde_sans_reference_a_une_adequation_supprimee(
    engine, client, doublon, de_a, de_b, gardee
):
    a, b = doublon
    adequations = dict(_adequations(engine))
    _ajouter(
        engine,
        *(
            Label(
                offre_id=offre_id,
                valeur=label[0],
                adequation_id=adequations[offre_id],
                donne_le=label[1],
            )
            for offre_id, label in ((a, de_a), (b, de_b))
            if label
        ),
    )

    assert _fusionner(client, a, b).status_code == 200

    with Session(engine) as session:
        [label] = session.scalars(select(Label))
        assert (label.offre_id, label.valeur) == (b, gardee)
        assert label.adequation_id == (adequations[b] if gardee == "go" else None)


@pytest.mark.parametrize(
    ("de_a", "de_b", "gardee"),
    [(TOT, None, TOT), (None, TOT, TOT), (TARD, TOT, TARD), (TOT, TARD, TARD)],
)
def test_la_presentation_la_plus_recente_est_gardee(engine, client, doublon, de_a, de_b, gardee):
    a, b = doublon
    _ajouter(
        engine,
        *(
            PresentationOffre(offre_id=offre_id, presentee_le=quand, par="digest")
            for offre_id, quand in ((a, de_a), (b, de_b))
            if quand
        ),
    )

    assert _fusionner(client, a, b).status_code == 200

    with Session(engine) as session:
        [presentation] = session.scalars(select(PresentationOffre))
        assert (presentation.offre_id, en_utc(presentation.presentee_le)) == (b, gardee)


@pytest.mark.parametrize("candidatee", ["a", "b"])
def test_la_candidature_et_son_dossier_sont_a_l_offre_gardee_meme_apres_reconstruction(
    engine, client, depot, doublon, candidatee
):
    a, b = doublon
    dossier = client.post(
        "/api/candidatures", json={"offre_id": a if candidatee == "a" else b}
    ).json()["dossier"]

    assert _fusionner(client, a, b).status_code == 200

    def rattachee_a_b() -> bool:
        with Session(engine) as session:
            return lire_candidature(session, dossier).offre_id == b

    assert rattachee_a_b()
    with Session(engine) as session:
        assert lire_dossier(session, dossier).offre_id == b
    assert client.get(f"/api/offres/{b}").json()["dossier"] == dossier
    reconstruire_cache(depot, engine)
    assert rattachee_a_b()


def _refusee_sans_rien_changer(engine, client, connecteur, a, b) -> str:
    """Le refus, le même à l'aperçu et à la fusion."""
    avant, travaux = _tout(engine), _travaux(connecteur)
    apercu = _apercu(client, a, b).json()
    reponse = _fusionner(client, a, b)
    assert reponse.status_code == 409
    assert reponse.json() == {"detail": apercu["refus"]}
    assert _tout(engine) == avant
    assert _travaux(connecteur) == travaux
    return apercu["refus"]


def test_deux_candidatures_sont_refusees(engine, client, connecteur, doublon):
    a, b = doublon
    for offre_id in doublon:
        assert client.post("/api/candidatures", json={"offre_id": offre_id}).status_code == 201

    assert "Candidature" in _refusee_sans_rien_changer(engine, client, connecteur, a, b)


@pytest.mark.parametrize("au_golden", ["a", "b"])
@pytest.mark.parametrize("origine", ["candidature", "alerte", "tirage"])
def test_une_offre_du_golden_set_est_refusee_sans_rien_reveler(
    engine, client, connecteur, doublon, a_l_aveugle, au_golden, origine
):
    a, b = doublon
    a_l_aveugle(a if au_golden == "a" else b, origine)

    assert "golden set" in _refusee_sans_rien_changer(engine, client, connecteur, a, b)

    apercu = _apercu(client, a, b).json()
    assert apercu["decision"] is None
    assert set(apercu) == {"gardee", "absorbee", "decision", "refus"}
    assert set(apercu["gardee"]) == {"offre_id", "entreprise", "titre", "ville"}


def test_une_offre_sortie_du_golden_set_fusionne_et_le_reste(engine, client, doublon, a_l_aveugle):
    a, b = doublon
    a_l_aveugle(a)
    with Session(engine) as session, session.begin():
        golden = session.get_one(OffreGolden, a)
        golden.sortie_le = golden.devoilee_le = TOT

    assert _fusionner(client, a, b).status_code == 200

    with Session(engine) as session:
        [golden] = session.scalars(select(OffreGolden))
        assert (golden.offre_id, golden.id_golden) == (b, f"alerte_{a}")


def test_deux_offres_d_ats_sont_refusees(engine, client, connecteur, offre):
    """Le polling recréerait à chaque passage l'Offre dont la clé d'ATS serait perdue."""
    a = offre("Pixelia via Lumen", "https://apply.workable.com/pixelia/j/ABC123/")
    b = offre("Pixelia", GREENHOUSE)

    assert "ATS" in _refusee_sans_rien_changer(engine, client, connecteur, a, b)


def test_l_offre_gardee_prend_la_cle_d_ats_et_les_champs_qui_lui_manquent(engine, client, offre):
    a, b = offre("Pixelia via Lumen", GREENHOUSE), offre("Pixelia", CARRIERE)
    with Session(engine) as session, session.begin():
        de_a, de_b = session.get_one(OffreCanonique, a), session.get_one(OffreCanonique, b)
        de_a.contrat, de_a.teletravail, de_b.contrat = "cdd", "hybride", "cdi"
        de_a.lectures_sans_offre, de_b.ville = 2, ""
        de_a.ouverte_le, de_a.derniere_vue_le = TARD, TARD

    assert _fusionner(client, a, b).status_code == 200

    with Session(engine) as session:
        gardee = session.get_one(OffreCanonique, b)
        assert (gardee.cle_ats, gardee.lectures_sans_offre) == ("greenhouse:pixelia:4000001", 2)
        assert (gardee.contrat, gardee.teletravail, gardee.ville) == ("cdi", "hybride", "Paris")
        assert en_utc(gardee.ouverte_le) == en_utc(gardee.derniere_vue_le) == TARD


@pytest.mark.parametrize(
    "ordre",
    ["UPDATE apparition", "DELETE FROM adequation", "DELETE FROM offre_canonique"],
)
def test_une_erreur_au_milieu_laisse_les_deux_offres_intactes(
    engine, client, connecteur, doublon, ordre
):
    a, b = doublon
    client.post("/api/candidatures", json={"offre_id": a})
    _ajouter(
        engine,
        PresentationOffre(offre_id=a, presentee_le=TOT, par="digest"),
        PresentationOffre(offre_id=b, presentee_le=TARD, par="digest"),
    )
    avant, travaux = _tout(engine), _travaux(connecteur)
    pannes = []

    def tomber(*args):
        if args[2].startswith(ordre):
            pannes.append(ordre)
            raise ConnectionError("base perdue")

    event.listen(engine, "before_cursor_execute", tomber)
    try:
        assert _fusionner(client, a, b).status_code == 500
    finally:
        event.remove(engine, "before_cursor_execute", tomber)

    assert pannes == [ordre]
    assert _tout(engine) == avant
    assert _travaux(connecteur) == travaux


def test_l_apercu_montre_les_deux_offres_sans_rien_changer(engine, client, doublon):
    a, b = doublon
    avant = _tout(engine)

    assert _apercu(client, a, b).json() == {
        "gardee": {"offre_id": b, "entreprise": "Pixelia", "titre": "Ingénieur data",
                   "ville": "Paris"},
        "absorbee": {"offre_id": a, "entreprise": "Pixelia via Lumen", "titre": "Ingénieur data",
                     "ville": "Paris"},
        "decision": None,
        "refus": None,
    }  # fmt: skip
    assert _tout(engine) == avant


def test_une_offre_inconnue_ou_elle_meme_ne_fusionne_pas(engine, client, doublon):
    a, b = doublon
    avant = _tout(engine)

    for absorbee, gardee, statut in ((999, b, 404), (a, 999, 404), (b, b, 422)):
        assert _apercu(client, absorbee, gardee).status_code == statut
        assert _fusionner(client, absorbee, gardee).status_code == statut
    assert _tout(engine) == avant


def test_une_nouvelle_alerte_pour_l_offre_absorbee_rejoint_l_offre_gardee(engine, client, doublon):
    a, b = doublon
    assert _fusionner(client, a, b).status_code == 200

    with Session(engine) as session, session.begin():
        revue = enregistrer_offre(
            session,
            vue_le=VUE_LE + timedelta(days=60),  # hors de la fenêtre de la clé floue
            entreprise="Pixelia via Lumen",
            titre="Ingénieur data",
            url=LINKEDIN.replace("/jobs/", "/comm/jobs/") + "?trackingId=xyz",
        )
        assert (revue.creee, revue.offre.id) == (False, b)


def test_la_fusion_connait_toutes_les_tables_qui_referencent_une_offre():
    """Une nouvelle référence à `offre_canonique` ou à `adequation` est à traiter dans
    `suivi.fusion`, puis à ajouter ici."""
    references = {
        (table.name, cle.parent.name)
        for table in OffreCanonique.metadata.sorted_tables
        for cle in table.foreign_keys
        if cle.column.table.name in ("offre_canonique", "adequation")
    }

    assert references == {
        ("adequation", "offre_id"),
        ("apparition", "offre_id"),
        ("candidature", "offre_id"),
        ("dossier_candidature", "offre_id"),
        ("label", "adequation_id"),
        ("label", "offre_id"),
        ("offre_golden", "offre_id"),
        ("offre_triee", "offre_id"),
        ("presentation_offre", "offre_id"),
    }


class _Contexte:
    """Le contexte de l'Adéquation, dont la lecture laisse le temps d'une fusion."""

    def __init__(self, pendant=lambda: None) -> None:
        self._pendant = pendant

    async def lire(self):
        await asyncio.to_thread(self._pendant)
        raise AssertionError("l'Adéquation de l'Offre absorbée a continué")


@pytest.fixture
def travailler(engine_du_processus, engine, monkeypatch):
    """Fait passer un vrai worker sur l'Adéquation d'une Offre ; renvoie l'état des travaux."""
    push = PushFactice()
    monkeypatch.setattr(processus, "push_du_processus", lambda: push)
    monkeypatch.setattr(processus, "horloge_du_processus", lambda: HorlogeReglable(LE_30))

    def _travailler(offre_id: int, *, reevaluer=False, evaluer=None) -> list[tuple[str, int]]:
        connecteur = InMemoryConnector()
        pipeline = PipelineAdequation(
            engine=engine, socle=Mock(), contexte=_Contexte(), registre_ats={},
            horloge=HorlogeReglable(LE_30),
        )  # fmt: skip
        if evaluer is not None:
            pipeline.evaluer = AsyncMock(side_effect=lambda *_, **__: evaluer(pipeline))
        worker = construire_app(connecteur, Mock(), (), pipeline_adequation=lambda: pipeline)

        async def scenario():
            async with worker.open_async():
                await mettre_en_file_adequation(worker, offre_id, reevaluer=reevaluer)
                await worker.run_worker_async(wait=False, install_signal_handlers=False)

        asyncio.run(scenario())
        return [(j["status"], j["attempts"]) for j in connecteur.jobs.values()]

    return _travailler


@pytest.mark.parametrize("reevaluer", [False, True])
def test_un_travail_en_attente_pour_l_offre_absorbee_se_termine_sans_la_recreer(
    engine, client, doublon, travailler, reevaluer
):
    a, b = doublon
    assert _fusionner(client, a, b).status_code == 200
    avant = _tout(engine)

    assert travailler(a, reevaluer=reevaluer) == [("succeeded", 1)]

    assert _tout(engine) == avant


def test_un_travail_en_cours_pendant_la_fusion_se_termine_sans_recreer_l_offre(
    engine, client, doublon, travailler
):
    """L'Adéquation de A s'enregistre après la fusion : la base la refuse."""
    a, b = doublon

    def evaluer(pipeline):
        assert _fusionner(client, a, b).status_code == 200
        with Session(engine) as session:
            de_b = session.scalars(select(Adequation)).one()
            valeurs = {
                c.key: getattr(de_b, c.key) for c in Adequation.__table__.columns if c.key != "id"
            }
        return pipeline._inserer(Adequation(**valeurs | {"offre_id": a}))

    assert travailler(a, evaluer=evaluer) == [("succeeded", 1)]

    assert [offre_id for offre_id, _ in _adequations(engine)] == [b]
    with Session(engine) as session:
        assert {x.offre_id for x in session.scalars(select(Apparition))} == {b}


def test_une_fusion_au_moment_ou_l_adequation_s_enregistre_termine_le_travail(
    engine, client, doublon, travailler
):
    """L'Adéquation de A est supprimée entre sa lecture et son écriture."""
    a, b = doublon

    def evaluer(pipeline):
        with Session(engine) as session:
            de_a = session.scalars(select(Adequation).where(Adequation.offre_id == a)).one()
            assert _fusionner(client, a, b).status_code == 200
            de_a.synthese = "Trop tard."
            session.flush()

    assert travailler(a, evaluer=evaluer) == [("succeeded", 1)]
    assert [offre_id for offre_id, _ in _adequations(engine)] == [b]


def test_une_erreur_de_base_sur_une_offre_qui_existe_reste_un_echec(engine, doublon, travailler):
    _, b = doublon

    def evaluer(pipeline):
        return pipeline._inserer(Adequation(offre_id=b))

    assert travailler(b, evaluer=evaluer) == [("failed", 1)]
