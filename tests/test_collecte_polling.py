"""Polling des Entreprises cibles : le board de chaque Entreprise cible de `entreprises_cibles.yaml`
est lu par l'API de son ATS (réponses enregistrées), ses nouvelles Offres sont enregistrées pour
le pipeline d'Adéquation, et l'état technique de chaque entreprise est tenu dans la base.

Le seam est `poller_entreprises_cibles` (et la lecture `etats_entreprises_cibles`), sur le Dépôt
emploi factice, une base migrée et l'horloge réglable.
"""

import copy
import datetime as dt
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.polling import poller_entreprises_cibles
from assistant_emploi.collecte.service import en_utc, enregistrer_offre
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.exploitation.entreprises_cibles import (
    compter_entreprises_cassees,
    etats_entreprises_cibles,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.candidatures import creer_candidature
from assistant_emploi.suivi.suggestions import lister_suggestions

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
FIXTURES = RACINE / "tests" / "fixtures" / "ats"
LE_7_DECEMBRE_A_10H = datetime(2026, 12, 7, 10, 0, tzinfo=PARIS)

GH = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs?content=true"


def _json(nom: str):
    return json.loads((FIXTURES / nom).read_text(encoding="utf-8"))


@pytest.fixture
def entreprises(tmp_path):
    """Monte un Dépôt emploi factice dont `entreprises_cibles.yaml` vaut le texte donné."""

    def _monter(yaml: str):
        persona = shutil.copytree(PERSONA, tmp_path / "persona")
        (persona / "entreprises_cibles.yaml").write_text(yaml, encoding="utf-8")
        return depot_factice(persona, tmp_path / "depot")

    return _monter


ROBOTIQUE = """\
- nom: Exemple Robotique
  acces:
    type: ats
    ats: greenhouse
    slug: exemple-robotique
  ajout: manuel
"""


@pytest.fixture
def horloge():
    return HorlogeReglable(LE_7_DECEMBRE_A_10H)


def _cles_ats(engine, ids) -> list[str]:
    with Session(engine) as session:
        return sorted(
            session.scalars(select(OffreCanonique.cle_ats).where(OffreCanonique.id.in_(ids)))
        )


def test_seules_les_nouvelles_offres_du_board_sont_enregistrees_pour_l_adequation(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    board = _json("greenhouse_board.json")
    premier = copy.deepcopy(board)
    premier["jobs"] = board["jobs"][:2]
    client = ClientEnregistre({GH: Reponse(200, premier)})

    resultat = poller_entreprises_cibles(depot, engine, client, horloge)

    assert _cles_ats(engine, resultat.nouvelles) == [
        "greenhouse:exemple-robotique:1083376959",
        "greenhouse:exemple-robotique:2106255280",
    ]
    horloge.avancer(timedelta(hours=2))
    client = ClientEnregistre({GH: Reponse(200, board)})

    resultat = poller_entreprises_cibles(depot, engine, client, horloge)

    assert _cles_ats(engine, resultat.nouvelles) == ["greenhouse:exemple-robotique:7217924665"]
    with Session(engine) as session:
        offre = session.scalar(
            select(OffreCanonique).where(OffreCanonique.id == resultat.nouvelles[0])
        )
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Exemple Robotique",
            "Responsable Partenariats (H/F)",
            "Paris",
        )
        assert offre.texte_le_plus_long  # le texte complet de l'ATS est déjà là
        assert offre.apparitions[0].source == "greenhouse"


CADENCE = """\
- nom: Cadence Exemple
  acces:
    type: ats
    ats: lever
    slug: cadence-exemple
    instance: eu
  ajout: manuel
"""
LEVER_EU = "https://api.eu.lever.co/v0/postings/cadence-exemple?mode=json"


def _etats(engine, horloge) -> dict:
    with Session(engine) as session:
        return {e.nom: e for e in etats_entreprises_cibles(session, horloge)}


def test_un_board_en_404_marque_l_entreprise_cassee_sans_arreter_les_autres(
    engine, entreprises, horloge
):
    depot = entreprises(CADENCE + ROBOTIQUE)
    client = ClientEnregistre(
        {LEVER_EU: Reponse(404, None), GH: Reponse(200, _json("greenhouse_board.json"))}
    )

    resultat = poller_entreprises_cibles(depot, engine, client, horloge)

    assert len(resultat.nouvelles) == 3  # Exemple Robotique est lue malgré tout
    etats = _etats(engine, horloge)
    assert etats["Cadence Exemple"].cassee
    assert "inconnu" in etats["Cadence Exemple"].erreur
    assert etats["Cadence Exemple"].dernier_polling_le == LE_7_DECEMBRE_A_10H
    assert not etats["Exemple Robotique"].cassee
    assert etats["Exemple Robotique"].erreur is None
    with Session(engine) as session:
        assert compter_entreprises_cassees(session) == 1


def test_une_entreprise_cassee_qui_repond_de_nouveau_ne_l_est_plus(engine, entreprises, horloge):
    depot = entreprises(CADENCE)
    poller_entreprises_cibles(depot, engine, ClientEnregistre({LEVER_EU: Reponse(404)}), horloge)
    horloge.avancer(timedelta(hours=2))
    board = Reponse(200, _json("lever_eu_board.json"))

    poller_entreprises_cibles(depot, engine, ClientEnregistre({LEVER_EU: board}), horloge)

    etat = _etats(engine, horloge)["Cadence Exemple"]
    assert (etat.cassee, etat.erreur) == (False, None)
    with Session(engine) as session:
        assert compter_entreprises_cassees(session) == 0


def test_une_panne_de_l_ats_est_notee_sans_casser_l_entreprise_ni_arreter_le_polling(
    engine, entreprises, horloge
):
    depot = entreprises(CADENCE + ROBOTIQUE)
    client = ClientEnregistre(
        {LEVER_EU: Reponse(503, None), GH: Reponse(200, _json("greenhouse_board.json"))}
    )

    resultat = poller_entreprises_cibles(depot, engine, client, horloge)

    assert len(resultat.nouvelles) == 3
    etat = _etats(engine, horloge)["Cadence Exemple"]
    assert not etat.cassee
    assert "503" in etat.erreur


CONSEIL = """\
- nom: Conseil Exemple
  acces:
    type: ats
    ats: smartrecruiters
    slug: ConseilExemple
  ajout: manuel
"""
SR = "https://api.smartrecruiters.com/v1/companies/ConseilExemple/postings"
SR_PAGE = f"{SR}?limit=100&offset=0&country=fr"
SR_DETAILS = {
    f"{SR}/602465370084639": Reponse(200, _json("smartrecruiters_offre.json")),
    f"{SR}/{_json('smartrecruiters_offre_2.json')['id']}": Reponse(
        200, _json("smartrecruiters_offre_2.json")
    ),
}


SR_MONDE = f"{SR}?limit=1&offset=0"
SR_VIDE = Reponse(200, _json("smartrecruiters_vide.json"))


def test_un_board_a_l_etag_inchange_n_est_pas_relu(engine, entreprises, horloge):
    depot = entreprises(CONSEIL)
    page = Reponse(200, _json("smartrecruiters_board.json"), {"ETag": 'W/"34-v1"'})
    premier = ClientEnregistre({SR_PAGE: page, **SR_DETAILS})
    assert len(poller_entreprises_cibles(depot, engine, premier, horloge).nouvelles) == 2
    horloge.avancer(timedelta(hours=2))
    second = ClientEnregistre({SR_PAGE: page, **SR_DETAILS})

    resultat = poller_entreprises_cibles(depot, engine, second, horloge)

    assert resultat.nouvelles == []
    assert second.appels == [SR_PAGE]  # 304 : ni la liste ni le détail des Offres ne sont relus
    etat = _etats(engine, horloge)["Conseil Exemple"]
    assert (etat.erreur, etat.etag) == (None, 'W/"34-v1"')
    assert etat.dernier_polling_le == LE_7_DECEMBRE_A_10H + timedelta(hours=2)


def test_un_board_smartrecruiters_vide_n_est_pas_casse_mais_devient_suspect_apres_90_jours(
    engine, entreprises, horloge
):
    depot = entreprises(CONSEIL)
    vide = ClientEnregistre({SR_PAGE: SR_VIDE, SR_MONDE: SR_VIDE})
    poller_entreprises_cibles(depot, engine, vide, horloge)
    etat = _etats(engine, horloge)["Conseil Exemple"]
    assert (etat.cassee, etat.suspecte, etat.erreur) == (False, False, None)

    horloge.avancer(timedelta(days=89))
    poller_entreprises_cibles(depot, engine, vide, horloge)
    assert not _etats(engine, horloge)["Conseil Exemple"].suspecte

    horloge.avancer(timedelta(days=1))
    poller_entreprises_cibles(depot, engine, vide, horloge)
    etat = _etats(engine, horloge)["Conseil Exemple"]
    assert (etat.cassee, etat.suspecte) == (False, True)


def test_un_board_smartrecruiters_qui_publie_de_nouveau_n_est_plus_suspect(
    engine, entreprises, horloge
):
    depot = entreprises(CONSEIL)
    vide = ClientEnregistre({SR_PAGE: SR_VIDE, SR_MONDE: SR_VIDE})
    poller_entreprises_cibles(depot, engine, vide, horloge)
    horloge.avancer(timedelta(days=100))
    board = Reponse(200, _json("smartrecruiters_board.json"))

    poller_entreprises_cibles(
        depot, engine, ClientEnregistre({SR_PAGE: board, **SR_DETAILS}), horloge
    )

    assert not _etats(engine, horloge)["Conseil Exemple"].suspecte


def _pre_trier(engine, offre_id: int, *, eliminee: bool, le: datetime) -> None:
    """Enregistre le Pré-tri d'une Offre (sans LLM) : éliminée, ou passée à l'Adéquation
    complète."""
    with Session(engine) as session, session.begin():
        session.add(
            Adequation(
                offre_id=offre_id,
                evaluee_le=le.astimezone(UTC),  # comme le pipeline : SQLite oublie le fuseau
                etape="terminee" if eliminee else "pre_tri_fait",
                version_prompt_pre_tri="pre_tri.v1",
                modele_pre_tri="factice",
                estimation=50,
                champs={"titre": "Ingénieur"},
                eliminations=[{"critere": "contrat", "motif": "stage"}] if eliminee else [],
                etape_elimination="pre_tri" if eliminee else None,
                alerte_immediate=False,
            )
        )


def test_une_entreprise_sans_offre_passant_le_pre_tri_depuis_90_jours_est_signalee(
    engine, entreprises, horloge
):
    depot = entreprises(CADENCE + ROBOTIQUE)
    client = ClientEnregistre(
        {
            LEVER_EU: Reponse(200, _json("lever_eu_board.json")),
            GH: Reponse(200, _json("greenhouse_board.json")),
        }
    )
    nouvelles = poller_entreprises_cibles(depot, engine, client, horloge).nouvelles
    cadence = [i for i in nouvelles if i in _ids_de(engine, "lever:cadence-exemple:")]
    robotique = [i for i in nouvelles if i in _ids_de(engine, "greenhouse:exemple-robotique:")]
    for offre_id in cadence:  # toutes éliminées au Pré-tri
        _pre_trier(engine, offre_id, eliminee=True, le=LE_7_DECEMBRE_A_10H)
    _pre_trier(engine, robotique[0], eliminee=False, le=LE_7_DECEMBRE_A_10H + timedelta(days=30))

    horloge.avancer(timedelta(days=89))
    assert not any(e.signalee for e in _etats(engine, horloge).values())

    horloge.avancer(timedelta(days=1))
    etats = _etats(engine, horloge)
    assert (etats["Cadence Exemple"].signalee, etats["Exemple Robotique"].signalee) == (
        True,
        False,
    )

    horloge.avancer(timedelta(days=31))  # 90 jours après son dernier Pré-tri passé (heure d'été)
    assert _etats(engine, horloge)["Exemple Robotique"].signalee


def _ids_de(engine, prefixe: str) -> set[int]:
    with Session(engine) as session:
        return set(
            session.scalars(
                select(OffreCanonique.id).where(OffreCanonique.cle_ats.startswith(prefixe))
            )
        )


ASHBY = """\
- nom: Exemple Ashby
  acces:
    type: ats
    ats: ashby
    slug: exemple-ashby
  ajout: manuel
"""
ASHBY_URL = "https://api.ashbyhq.com/posting-api/job-board/exemple-ashby"


def test_un_board_illisible_n_empeche_ni_la_mise_en_file_des_precedents_ni_la_lecture_des_suivants(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE + ASHBY + CADENCE)
    deja_lus = ClientEnregistre(  # un premier passage sur des boards vides
        {
            GH: Reponse(200, {"jobs": []}),
            ASHBY_URL: Reponse(200, {"jobs": []}),
            LEVER_EU: Reponse(200, []),
        }
    )
    poller_entreprises_cibles(depot, engine, deja_lus, horloge)
    client = ClientEnregistre(
        {
            GH: Reponse(200, _json("greenhouse_board.json")),
            ASHBY_URL: Reponse(200, None),  # corps 200 qui n'est pas du JSON
            LEVER_EU: Reponse(200, _json("lever_eu_board.json")),
        }
    )
    en_file: list[list[int]] = []

    resultat = poller_entreprises_cibles(
        depot, engine, client, horloge, mettre_en_file=en_file.append
    )

    # au fil des boards, sans celui en échec ; l'Offre aux États-Unis n'y part pas
    assert [len(lot) for lot in en_file] == [2, 3]
    assert sorted(resultat.en_file) == sorted(en_file[0] + en_file[1])
    assert len(resultat.nouvelles) == 6
    etats = _etats(engine, horloge)
    assert etats["Exemple Ashby"].erreur
    assert not etats["Exemple Ashby"].cassee
    assert etats["Cadence Exemple"].erreur is None


def test_une_entreprise_cassee_retiree_du_fichier_ne_compte_plus(engine, entreprises, horloge):
    depot = entreprises(CADENCE + ROBOTIQUE)
    client = ClientEnregistre(
        {LEVER_EU: Reponse(404), GH: Reponse(200, _json("greenhouse_board.json"))}
    )
    poller_entreprises_cibles(depot, engine, client, horloge)
    depot.retirer_entreprise_cible("lever", "cadence-exemple")  # Théo, à la main
    horloge.avancer(timedelta(hours=2))

    poller_entreprises_cibles(depot, engine, client, horloge)

    assert list(_etats(engine, horloge)) == ["Exemple Robotique"]
    with Session(engine) as session:
        assert compter_entreprises_cassees(session) == 0


def test_une_offre_revue_au_polling_reste_reconnaissable_par_la_cle_floue(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    client = ClientEnregistre({GH: Reponse(200, _json("greenhouse_board.json"))})
    poller_entreprises_cibles(depot, engine, client, horloge)
    horloge.avancer(timedelta(days=35))
    poller_entreprises_cibles(depot, engine, client, horloge)  # toujours publiée
    horloge.avancer(timedelta(days=5))

    with Session(engine) as session, session.begin():
        alerte = enregistrer_offre(  # la même Offre, vue dans un email d'alerte à J+40
            session,
            vue_le=horloge.maintenant(),
            source="Welcome to the Jungle",
            entreprise="Exemple Robotique",
            titre="Responsable Partenariats (H/F)",
            ville="Paris",
        )

    assert not alerte.creee


def test_un_board_smartrecruiters_sans_offre_en_france_mais_actif_ailleurs_n_est_pas_suspect(
    engine, entreprises, horloge
):
    depot = entreprises(CONSEIL)
    client = ClientEnregistre(
        {
            SR_PAGE: Reponse(200, _json("smartrecruiters_vide.json")),
            SR_MONDE: Reponse(
                200, _json("smartrecruiters_board.json")
            ),  # des Offres hors de France
        }
    )
    poller_entreprises_cibles(depot, engine, client, horloge)
    horloge.avancer(timedelta(days=100))

    poller_entreprises_cibles(depot, engine, client, horloge)

    assert not _etats(engine, horloge)["Conseil Exemple"].suspecte


def _lever_date(*jours: int | None) -> list:
    """Le board Lever UE, ses Offres publiées il y a `jours` jours (None : sans date)."""
    board = _json("lever_eu_board.json")
    for offre, age in zip(board, jours, strict=True):
        if age is None:
            offre.pop("createdAt", None)
        else:
            moment = LE_7_DECEMBRE_A_10H - timedelta(days=age)
            offre["createdAt"] = int(moment.timestamp() * 1000)
    return board


def test_au_premier_passage_seules_les_offres_des_7_derniers_jours_partent_en_file(
    engine, entreprises, horloge
):
    depot = entreprises(CADENCE)
    client = ClientEnregistre({LEVER_EU: Reponse(200, _lever_date(2, 30, None))})
    en_file: list[int] = []

    resultat = poller_entreprises_cibles(
        depot, engine, client, horloge, mettre_en_file=en_file.extend
    )

    assert len(resultat.nouvelles) == 3  # toutes enregistrées, pour être reconnues ensuite
    assert en_file == resultat.en_file == [resultat.nouvelles[0]]  # l'ancienne, la sans-date : non


def test_apres_le_premier_passage_toute_nouvelle_offre_part_en_file(engine, entreprises, horloge):
    depot = entreprises(CADENCE)
    poller_entreprises_cibles(  # premier passage : board vide
        depot, engine, ClientEnregistre({LEVER_EU: Reponse(200, [])}), horloge
    )
    horloge.avancer(timedelta(hours=2))
    client = ClientEnregistre({LEVER_EU: Reponse(200, _lever_date(2, 30, None))})

    resultat = poller_entreprises_cibles(depot, engine, client, horloge)

    assert sorted(resultat.en_file) == sorted(resultat.nouvelles)
    assert len(resultat.en_file) == 3


def test_une_offre_hors_de_france_est_enregistree_sans_partir_en_file(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)
    poller_entreprises_cibles(  # premier passage : board vide
        depot, engine, ClientEnregistre({GH: Reponse(200, {"jobs": []})}), horloge
    )
    client = ClientEnregistre({GH: Reponse(200, _json("greenhouse_board.json"))})

    resultat = poller_entreprises_cibles(depot, engine, client, horloge)

    assert len(resultat.nouvelles) == 3
    assert _cles_ats(engine, resultat.en_file) == [  # « United States Remote » est écartée
        "greenhouse:exemple-robotique:2106255280",
        "greenhouse:exemple-robotique:7217924665",
    ]


# --- Offres disparues de leur Source ---


def _board_sans_la_derniere() -> dict:
    board = copy.deepcopy(_json("greenhouse_board.json"))
    board["jobs"] = board["jobs"][:2]
    return board


def _relever(depot, engine, horloge, board, **options):
    horloge.avancer(timedelta(hours=2))
    client = ClientEnregistre({GH: Reponse(200, board)})
    return poller_entreprises_cibles(depot, engine, client, horloge, **options)


def _offre_par_cle(engine, cle_ats: str) -> OffreCanonique:
    with Session(engine) as session:
        return session.scalar(select(OffreCanonique).where(OffreCanonique.cle_ats == cle_ats))


MANQUANTE = "greenhouse:exemple-robotique:7217924665"


def test_une_offre_absente_de_trois_releves_reussies_de_suite_est_disparue(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))

    _relever(depot, engine, horloge, _board_sans_la_derniere())
    _relever(depot, engine, horloge, _board_sans_la_derniere())
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is None

    _relever(depot, engine, horloge, _board_sans_la_derniere())

    offre = _offre_par_cle(engine, MANQUANTE)
    assert en_utc(offre.disparue_le) == horloge.maintenant()
    assert offre.disparue_de == "greenhouse:exemple-robotique"
    assert _offre_par_cle(engine, "greenhouse:exemple-robotique:1083376959").disparue_le is None


def _relever_sans_effet(depot, engine, horloge):
    """Les relèves qui ne comptent jamais comme une absence : un board vide, une 404 (Board
    inconnu), une panne de l'ATS, puis un ETag inchangé (304)."""
    avec_etag = Reponse(200, _board_sans_la_derniere(), {"ETag": 'W/"v1"'})
    for reponse in (
        Reponse(200, {"jobs": []}),
        Reponse(404, None),
        Reponse(500, None),
        avec_etag,  # nouvel ETag : une lecture réussie, qui compte (voir l'appelant)
        avec_etag,  # même ETag : 304
    ):
        horloge.avancer(timedelta(hours=2))
        client = ClientEnregistre({GH: reponse})
        poller_entreprises_cibles(depot, engine, client, horloge)


def test_un_board_vide_une_404_une_panne_ou_un_etag_inchange_ne_comptent_pas_comme_absence(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))

    _relever_sans_effet(depot, engine, horloge)

    # Seule la lecture réussie à nouvel ETag a compté : une absence, pas trois.
    offre = _offre_par_cle(engine, MANQUANTE)
    assert (offre.disparue_le, offre.releves_sans_offre) == (None, 1)


def test_une_releve_neutre_ne_remet_pas_le_compteur_a_zero(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))
    _relever(depot, engine, horloge, _board_sans_la_derniere())
    _relever(depot, engine, horloge, _board_sans_la_derniere())

    for reponse in (Reponse(200, {"jobs": []}), Reponse(500, None)):
        horloge.avancer(timedelta(hours=2))
        poller_entreprises_cibles(depot, engine, ClientEnregistre({GH: reponse}), horloge)
    assert _offre_par_cle(engine, MANQUANTE).releves_sans_offre == 2

    _relever(depot, engine, horloge, _board_sans_la_derniere())

    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None


def test_une_offre_qui_reapparait_n_est_plus_disparue_et_son_compteur_repart_de_zero(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))
    _relever(depot, engine, horloge, _board_sans_la_derniere())
    _relever(depot, engine, horloge, _board_sans_la_derniere())

    _relever(depot, engine, horloge, _json("greenhouse_board.json"))  # elle revient à temps
    _relever(depot, engine, horloge, _board_sans_la_derniere())
    _relever(depot, engine, horloge, _board_sans_la_derniere())
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is None

    _relever(depot, engine, horloge, _board_sans_la_derniere())  # disparue...
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))  # ...puis de retour

    offre = _offre_par_cle(engine, MANQUANTE)
    assert (offre.disparue_le, offre.disparue_de, offre.releves_sans_offre) == (None, None, 0)


def test_le_nombre_de_releves_avant_disparition_se_regle(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))

    _relever(depot, engine, horloge, _board_sans_la_derniere(), releves_avant_disparition=1)

    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None


def _disparaitre(depot, engine, horloge, *, cle=MANQUANTE) -> None:
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))
    with Session(engine) as session:
        offre_id = _offre_par_cle(engine, cle).id
        creer_candidature(session, depot, offre_id, dt.date(2026, 12, 7))
        session.commit()
    for _ in range(3):
        _relever(depot, engine, horloge, _board_sans_la_derniere())


def test_la_disparition_d_une_offre_en_preparation_suggere_l_abandon(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)

    _disparaitre(depot, engine, horloge)

    with Session(engine) as session:
        suggestions = lister_suggestions(session)
    assert [(s.type, s.statut) for s in suggestions] == [("abandon", "en_attente")]
    assert suggestions[0].creee_le == horloge.maintenant()


def test_la_disparition_ne_suggere_rien_sans_candidature_et_une_seule_fois(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))
    for _ in range(3):
        _relever(depot, engine, horloge, _board_sans_la_derniere())
    with Session(engine) as session:
        assert lister_suggestions(session) == []

    _disparaitre(depot, engine, horloge)  # la Candidature vient après la disparition
    _relever(depot, engine, horloge, _board_sans_la_derniere())

    with Session(engine) as session:
        assert [s.type for s in lister_suggestions(session)] == ["abandon"]


def test_seules_les_offres_d_un_board_pollé_disparaissent(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)
    with Session(engine) as session:
        manuelle = enregistrer_offre(
            session,
            vue_le=horloge.maintenant(),
            entreprise="Exemple Robotique",
            titre="Technicien collé à la main",
            ville="Paris",
        ).offre.id
        session.commit()
    _relever(depot, engine, horloge, _json("greenhouse_board.json"))
    with Session(engine) as session:
        # Une Offre du board vue aussi par une alerte email : elle disparaît tout de même du board.
        enregistrer_offre(
            session,
            vue_le=horloge.maintenant(),
            source="alerte email",
            entreprise="Exemple Robotique",
            titre="Responsable Partenariats (H/F)",
            ville="Paris",
        )
        session.commit()

    for _ in range(3):
        _relever(depot, engine, horloge, _board_sans_la_derniere())

    with Session(engine) as session:
        assert session.get(OffreCanonique, manuelle).disparue_le is None
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None
