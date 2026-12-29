"""Une Offre à l'aveugle sans aucun texte (#150) : elle se lit avant son Label, ou « Texte
indisponible » la sort du golden set."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_engine, get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Label, OffreLabellisee
from assistant_emploi.evaluation.alerte_aveugle import tirer_pour_l_aveugle
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.alerte import envoyer_alerte_immediate
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.presentation import presenter
from assistant_emploi.suivi.tri import lire_fiche
from assistant_emploi.worker import processus
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
ORIGINES = pytest.mark.parametrize("origine", ["alerte", "tirage"])


@pytest.fixture
def horloge():
    return HorlogeReglable(datetime(2026, 12, 29, 9, tzinfo=PARIS))


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def client(engine, client_web, depot, horloge):
    client = client_web(job_queue=App(connector=InMemoryConnector()), depot=depot, horloge=horloge)

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


@pytest.fixture
def sans_texte(evaluer, a_l_aveugle):
    """Une Offre à l'aveugle dont aucune Source n'a donné le texte."""

    def _creer(entreprise: str = "Pixelia", origine: str = "alerte", **options) -> int:
        defauts = {"verdict": "postuler_sous_condition", "texte": None, "texte_complet": False}
        return a_l_aveugle(evaluer(entreprise, **(defauts | options)), origine)

    return _creer


def _labelliser(client, offre_id: int, valeur: str = "go"):
    return client.post(f"/api/labels/{offre_id}", json={"valeur": valeur})


def _sortir(client, offre_id: int):
    return client.post(f"/api/labels/{offre_id}/texte-indisponible")


def _poser_le_texte(client, description: str = "<p>Le poste, chez Pixelia.</p>"):
    return client.post(
        "/api/navigateur/offre/texte",
        json={"url": "https://example.com/pixelia/1", "json_ld": [], "description": description},
    )


def _du_tri(client, offre_id: int) -> dict:
    return next(o for o in client.get("/api/tri").json()["pile"] if o["id"] == offre_id)


def _aux_labels(client, offre_id: int) -> dict | None:
    pile = client.get("/api/labels").json()["pile"]
    return next((o for o in pile if o["id"] == offre_id), None)


def _golden(depot, offre_id: int, origine: str = "alerte") -> OffreLabellisee | None:
    offres = depot.golden_set().offres
    return next((o for o in offres if o.id == f"{origine}_{offre_id}"), None)


def _travaux(client) -> list[tuple[str, dict]]:
    return [(j["task_name"], j["args"]) for j in client.app.state.job_queue.connector.jobs.values()]


# Lire avant de labelliser


@ORIGINES
def test_le_label_d_une_offre_a_l_aveugle_sans_texte_est_refuse_autrement_qu_un_409(
    client, depot, sans_texte, origine
):
    offre_id = sans_texte(origine=origine)

    refus = _labelliser(client, offre_id)

    assert refus.status_code == 422  # le Tri avale un 409 : « déjà son Label »
    assert "texte" in refus.json()["detail"]
    assert _golden(depot, offre_id, origine) is None
    assert _du_tri(client, offre_id)["a_l_aveugle"] is True


def test_une_fois_le_texte_pose_l_offre_se_labellise_et_le_golden_set_le_recoit(
    client, depot, sans_texte
):
    offre_id = sans_texte()

    assert _poser_le_texte(client).json() == {"offre_id": offre_id, "adequation_relancee": False}

    for lue in (_du_tri(client, offre_id), _aux_labels(client, offre_id)):
        assert (lue["a_l_aveugle"], "chez Pixelia" in lue["texte"]) == (True, True)
    assert _labelliser(client, offre_id).status_code == 204
    assert "chez Pixelia" in _golden(depot, offre_id).texte


def test_apres_une_lecture_en_echec_l_offre_reste_a_l_aveugle_et_a_lire(client, sans_texte):
    offre_id = sans_texte()

    assert _poser_le_texte(client, "<div> </div>").status_code == 422

    for lue in (_du_tri(client, offre_id), _aux_labels(client, offre_id)):
        assert (lue["a_l_aveugle"], lue["texte"]) == (True, None)
    assert _labelliser(client, offre_id).status_code == 422


def test_une_offre_a_l_aveugle_dont_le_texte_est_partiel_se_labellise(client, depot, sans_texte):
    offre_id = sans_texte(texte="Un extrait…", texte_partiel=True)

    assert _labelliser(client, offre_id, "no_go").status_code == 204

    ecrite = _golden(depot, offre_id)
    assert (ecrite.texte, ecrite.texte_partiel) == ("Un extrait…", True)


def test_l_api_dit_que_le_texte_n_est_qu_un_extrait_jusqu_a_sa_lecture(client, sans_texte):
    offre_id = sans_texte(texte="Un extrait…", texte_partiel=True)
    lire = (_du_tri, _aux_labels)
    assert [vue(client, offre_id)["texte_partiel"] for vue in lire] == [True, True]

    assert _poser_le_texte(client).status_code == 200

    assert [vue(client, offre_id)["texte_partiel"] for vue in lire] == [False, False]


def test_l_api_ne_dit_rien_de_l_adequation_d_une_offre_a_lire(client, sans_texte):
    """Le même message pour toutes : rien ne distingue une éliminée d'une Offre conseillée."""
    ids = [
        sans_texte("Pixelia", score=61.5),
        sans_texte("Cobaltix", verdict="passer", score=12.5),
        sans_texte("Brumeval", elimination="pre_tri"),
    ]

    propres = {"id", "entreprise", "url"}
    for lire in (
        _du_tri,
        _aux_labels,
        lambda c, i: c.get(f"/api/offres/{i}").json(),
    ):
        vues = [{k: v for k, v in lire(client, i).items() if k not in propres} for i in ids]
        assert vues[0] == vues[1] == vues[2]
        for trahison in ("61.5", "12.5", "postuler", "passer", "stage"):
            assert trahison not in json.dumps(vues)


# « Texte indisponible »


@ORIGINES
def test_texte_indisponible_sort_l_offre_du_golden_set_et_devoile_son_adequation(
    client, depot, sans_texte, origine
):
    offre_id = sans_texte(origine=origine, score=61.5)
    avant = depot.golden_set()

    assert _sortir(client, offre_id).status_code == 204

    assert depot.golden_set() == avant
    assert _aux_labels(client, offre_id) is None
    devoilee = _du_tri(client, offre_id)
    assert (devoilee["a_l_aveugle"], devoilee["adequation"]["score"]) == (False, 61.5)
    assert _labelliser(client, offre_id).status_code == 404
    assert client.post(f"/api/offres/{offre_id}/ecarter", json={}).status_code == 204


def test_une_offre_sortie_n_entre_pas_dans_a_lire_et_reste_dans_la_pile(client, sans_texte):
    offre_id = sans_texte()  # « postuler sous condition », sans texte, avec son URL

    assert _sortir(client, offre_id).status_code == 204

    tri = client.get("/api/tri").json()
    assert ([o["id"] for o in tri["pile"]], tri["a_lire"]) == ([offre_id], [])


def test_la_sortie_d_une_offre_d_alerte_remet_son_adequation_en_file(client, sans_texte):
    d_alerte = sans_texte()
    de_tirage = sans_texte("Cobaltix", "tirage")

    _sortir(client, d_alerte)
    _sortir(client, de_tirage)

    # Sans réévaluation : la même Adéquation, dont le travail retente l'Entreprise cible.
    assert _travaux(client) == [("adequation.evaluer", {"offre_id": d_alerte})]


def test_une_offre_sortie_redevient_evaluable_si_son_texte_arrive(client, sans_texte):
    offre_id = sans_texte()
    _sortir(client, offre_id)
    client.app.state.job_queue.connector.jobs.clear()  # le worker a fait le travail de la sortie

    assert _poser_le_texte(client).json() == {"offre_id": offre_id, "adequation_relancee": True}

    assert _travaux(client) == [("adequation.evaluer", {"offre_id": offre_id, "reevaluer": True})]


def test_texte_indisponible_est_refuse_pour_une_offre_inconnue_ou_hors_golden_set(client, evaluer):
    ordinaire = evaluer("Pixelia", texte=None)

    assert _sortir(client, 4242).status_code == 404
    assert _sortir(client, ordinaire).status_code == 404


@ORIGINES
def test_texte_indisponible_sort_aussi_une_offre_qui_n_a_qu_un_extrait(
    client, depot, sans_texte, origine
):
    offre_id = sans_texte(origine=origine, texte="Un extrait…", texte_partiel=True)

    assert _sortir(client, offre_id).status_code == 204

    assert _golden(depot, offre_id, origine) is None
    assert _aux_labels(client, offre_id) is None
    assert _du_tri(client, offre_id)["a_l_aveugle"] is False


def test_texte_indisponible_est_refuse_pour_une_offre_au_texte_complet(client, sans_texte):
    offre_id = sans_texte(texte="Le poste, en entier.")

    assert _sortir(client, offre_id).status_code == 409
    assert _du_tri(client, offre_id)["a_l_aveugle"] is True


def test_texte_indisponible_est_refuse_pour_une_offre_deja_sortie(client, sans_texte):
    offre_id = sans_texte()
    _sortir(client, offre_id)

    assert _sortir(client, offre_id).status_code == 409
    assert len(_travaux(client)) == 1


def test_texte_indisponible_est_refuse_si_le_fichier_du_label_existe(client, depot, sans_texte):
    """Le Dépôt l'emporte (ADR 0001) : la base n'a pas encore vu ce Label."""
    offre_id = sans_texte()
    depot.ecrire_offre_labellisee(
        OffreLabellisee(
            id=f"alerte_{offre_id}",
            intitule="Ingénieur data",
            entreprise="Pixelia",
            lieu="Paris",
            source="Welcome to the Jungle",
            url=None,
            label=Label(valeur="go", motif=None, note=None, donne_le=date(2026, 12, 2)),
            texte="",
        )
    )

    refus = _sortir(client, offre_id)

    assert (refus.status_code, refus.json()["detail"]) == (409, "Cette Offre a déjà son Label")
    # Le refus la dévoile, comme celui d'un second Label : elle ne reste pas bloquée au Tri.
    assert _du_tri(client, offre_id)["a_l_aveugle"] is False
    assert _travaux(client) == [("adequation.evaluer", {"offre_id": offre_id})]
    assert _labelliser(client, offre_id).status_code == 409  # déjà son Label, texte ou non


# Ce que devient la ligne du golden set


def _nouvelles(session: Session, nombre: int, prefixe: str) -> list[int]:
    return [
        enregistrer_offre(
            session,
            source="LinkedIn",
            entreprise=f"{prefixe} {i}",
            titre="Ingénieur data",
            ville="Paris",
            url=f"https://example.com/{prefixe}/{i}",
            vue_le=datetime(2026, 12, 29, 8, tzinfo=UTC),
        ).offre.id
        for i in range(nombre)
    ]


def test_une_sortie_libere_sa_place_dans_la_cible_mais_pas_dans_le_plafond_du_jour(
    client, engine, horloge
):
    def tirer(offre_id: int, **options) -> bool:
        with Session(engine) as session, session.begin():
            return tirer_pour_l_aveugle(session, offre_id, "LinkedIn", horloge, part=100, **options)

    with Session(engine) as session, session.begin():
        premiere, deuxieme, troisieme = _nouvelles(session, 3, "tiree")
    assert tirer(premiere, cible=1)
    assert not tirer(deuxieme, cible=1)

    assert _sortir(client, premiere).status_code == 204

    assert not tirer(deuxieme, cible=1, par_source_et_jour=1)
    assert tirer(deuxieme, cible=1, par_source_et_jour=2)
    assert not tirer(troisieme, cible=1)


@pytest.fixture
def ignorer(depot, monkeypatch):
    """Fait tourner la tâche planifiée « offres_ignorees » (14 jours) à l'heure donnée."""
    monkeypatch.setattr(processus, "depot_du_processus", lambda: depot)
    get_engine.cache_clear()
    tache = next(t for t in TACHES_PLANIFIEES if t.nom == "offres_ignorees")

    def _ignorer(horloge) -> None:
        monkeypatch.setattr(processus, "horloge_du_processus", lambda: horloge)
        asyncio.run(tache.executer(None))

    yield _ignorer
    get_engine.cache_clear()


def test_le_delai_ignoree_d_une_offre_sortie_court_depuis_sa_sortie(
    client, sans_texte, session, ignorer, horloge
):
    offre_id = sans_texte()
    presenter(session, [offre_id], par="alerte", maintenant=datetime(2026, 12, 2, tzinfo=UTC))
    session.commit()
    _sortir(client, offre_id)

    ignorer(horloge)
    assert lire_fiche(session, offre_id).decision is None

    horloge.avancer(timedelta(days=14))
    ignorer(horloge)
    session.expire_all()
    assert lire_fiche(session, offre_id).decision == "ignoree"


@ORIGINES
def test_une_offre_sortie_ne_declenche_aucune_alerte_immediate(
    client, sans_texte, session, horloge, origine
):
    offre_id = sans_texte(origine=origine, verdict="postuler", score=95.0, alerte=True)
    assert _sortir(client, offre_id).status_code == 204
    push = PushFactice()

    assert envoyer_alerte_immediate(session, push, offre_id, horloge=horloge) is None
    assert push.envoyees == []


def test_une_offre_a_l_aveugle_sans_url_peut_sortir(client, session, sans_texte):
    offre_id = sans_texte()
    session.get_one(OffreCanonique, offre_id).apparitions[0].url = None
    session.commit()

    assert _du_tri(client, offre_id)["url"] is None
    assert _aux_labels(client, offre_id)["url"] is None
    assert _sortir(client, offre_id).status_code == 204
