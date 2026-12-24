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
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.models import AliasEntrepriseCible, Apparition, OffreCanonique
from assistant_emploi.collecte.polling import actualiser_alias, poller_entreprises_cibles
from assistant_emploi.collecte.service import en_utc, enregistrer_offre
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Envoi
from assistant_emploi.depot.port import Transition
from assistant_emploi.exploitation.entreprises_cibles import (
    compter_entreprises_cassees,
    etats_entreprises_cibles,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.cache import mettre_a_jour_cache
from assistant_emploi.suivi.candidatures import creer_candidature
from assistant_emploi.suivi.models import CandidatureEnCache, SuggestionEnBase
from assistant_emploi.suivi.suggestions import ecarter_suggestion, lister_suggestions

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
        assert offre.texte_retenu  # le texte complet de l'ATS est déjà là
        assert offre.apparitions[0].source == "greenhouse"


def _publiees(engine) -> dict[str, dt.date | None]:
    with Session(engine) as session:
        return {
            o.cle_ats: o.publiee_le
            for o in session.scalars(select(OffreCanonique).order_by(OffreCanonique.id))
        }


def test_la_date_de_publication_de_l_ats_va_sur_l_apparition_a_sa_creation(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    client = ClientEnregistre({GH: Reponse(200, _json("greenhouse_board.json"))})

    poller_entreprises_cibles(depot, engine, client, horloge)

    assert _publiees(engine) == {
        # `first_published`, pas `updated_at` (la mise à jour n'est pas la publication)
        "greenhouse:exemple-robotique:2106255280": dt.date(2026, 9, 16),
        "greenhouse:exemple-robotique:1083376959": dt.date(2026, 11, 11),
        "greenhouse:exemple-robotique:7217924665": dt.date(2026, 6, 26),
    }


def test_une_offre_deja_en_base_sans_date_de_publication_la_recoit_au_passage_suivant(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    client = ClientEnregistre({GH: Reponse(200, _json("greenhouse_board.json"))})
    poller_entreprises_cibles(depot, engine, client, horloge)
    with Session(engine) as session, session.begin():
        for apparition in session.scalars(select(Apparition)):
            apparition.publiee_le = None  # des Offres enregistrées avant la colonne
        offre = session.scalar(select(OffreCanonique).order_by(OffreCanonique.id))
        ailleurs = Apparition(
            offre_id=offre.id,
            source="linkedin",
            vue_le=LE_7_DECEMBRE_A_10H,
            url="https://exemple.test/1",
        )
        session.add(ailleurs)
        session.flush()
        ailleurs_id = ailleurs.id
    horloge.avancer(timedelta(hours=2))

    poller_entreprises_cibles(depot, engine, client, horloge)

    assert set(_publiees(engine).values()) == {
        dt.date(2026, 9, 16),
        dt.date(2026, 11, 11),
        dt.date(2026, 6, 26),
    }
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Apparition)) == 4
        assert session.get_one(Apparition, ailleurs_id).publiee_le is None  # autre Source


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
    depot.retirer_entreprise_cible("lever", "cadence-exemple")  # L'utilisateur, à la main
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


def _lire(depot, engine, horloge, board, **options):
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
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    _lire(depot, engine, horloge, _board_sans_la_derniere())
    _lire(depot, engine, horloge, _board_sans_la_derniere())
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is None

    _lire(depot, engine, horloge, _board_sans_la_derniere())

    offre = _offre_par_cle(engine, MANQUANTE)
    assert en_utc(offre.disparue_le) == horloge.maintenant()
    assert offre.disparue_de == "greenhouse:exemple-robotique"
    assert _offre_par_cle(engine, "greenhouse:exemple-robotique:1083376959").disparue_le is None


def _lire_sans_effet(depot, engine, horloge):
    """Les lectures qui ne comptent jamais comme une absence : un board vide, une 404 (Board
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
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    _lire_sans_effet(depot, engine, horloge)

    # Seule la lecture réussie à nouvel ETag a compté : une absence, pas trois.
    offre = _offre_par_cle(engine, MANQUANTE)
    assert (offre.disparue_le, offre.lectures_sans_offre) == (None, 1)


def test_une_releve_neutre_ne_remet_pas_le_compteur_a_zero(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))
    _lire(depot, engine, horloge, _board_sans_la_derniere())
    _lire(depot, engine, horloge, _board_sans_la_derniere())

    for reponse in (Reponse(200, {"jobs": []}), Reponse(500, None)):
        horloge.avancer(timedelta(hours=2))
        poller_entreprises_cibles(depot, engine, ClientEnregistre({GH: reponse}), horloge)
    assert _offre_par_cle(engine, MANQUANTE).lectures_sans_offre == 2

    _lire(depot, engine, horloge, _board_sans_la_derniere())

    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None


def test_une_offre_qui_reapparait_n_est_plus_disparue_et_son_compteur_repart_de_zero(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))
    _lire(depot, engine, horloge, _board_sans_la_derniere())
    _lire(depot, engine, horloge, _board_sans_la_derniere())

    _lire(depot, engine, horloge, _json("greenhouse_board.json"))  # elle revient à temps
    _lire(depot, engine, horloge, _board_sans_la_derniere())
    _lire(depot, engine, horloge, _board_sans_la_derniere())
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is None

    _lire(depot, engine, horloge, _board_sans_la_derniere())  # disparue...
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))  # ...puis de retour

    offre = _offre_par_cle(engine, MANQUANTE)
    assert (offre.disparue_le, offre.disparue_de, offre.lectures_sans_offre) == (None, None, 0)


def test_le_nombre_de_lectures_avant_disparition_se_regle(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    _lire(depot, engine, horloge, _board_sans_la_derniere(), lectures_avant_disparition=1)

    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None


def _disparaitre(depot, engine, horloge, *, cle=MANQUANTE) -> None:
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))
    with Session(engine) as session:
        offre_id = _offre_par_cle(engine, cle).id
        creer_candidature(session, depot, offre_id, dt.date(2026, 12, 7))
        session.commit()
    for _ in range(3):
        _lire(depot, engine, horloge, _board_sans_la_derniere())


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
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))
    for _ in range(3):
        _lire(depot, engine, horloge, _board_sans_la_derniere())
    with Session(engine) as session:
        assert lister_suggestions(session) == []

    _disparaitre(depot, engine, horloge)  # la Candidature vient après la disparition
    _lire(depot, engine, horloge, _board_sans_la_derniere())

    with Session(engine) as session:
        assert [s.type for s in lister_suggestions(session)] == ["abandon"]


def test_seules_les_offres_vues_sur_le_board_disparaissent(engine, entreprises, horloge):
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
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))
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
        _lire(depot, engine, horloge, _board_sans_la_derniere())

    with Session(engine) as session:
        assert session.get(OffreCanonique, manuelle).disparue_le is None
    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None


def test_une_offre_a_url_d_ats_collee_a_la_main_que_le_board_n_a_jamais_listee_ne_disparait_pas(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    with Session(engine) as session:
        collee = enregistrer_offre(
            session,
            vue_le=horloge.maintenant(),
            entreprise="Exemple Robotique",
            titre="Poste non listé",
            ville="Paris",
            url="https://boards.greenhouse.io/exemple-robotique/jobs/999",
        ).offre.id
        creer_candidature(session, depot, collee, dt.date(2026, 12, 7))
        session.commit()

    for _ in range(4):
        _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    with Session(engine) as session:
        assert session.get(OffreCanonique, collee).disparue_le is None
        assert lister_suggestions(session) == []


def test_un_board_en_double_dans_le_fichier_n_est_lu_qu_une_fois_par_tache(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE + ROBOTIQUE.replace("Exemple Robotique", "Exemple Robotique FR"))
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    _lire(depot, engine, horloge, _board_sans_la_derniere())
    _lire(depot, engine, horloge, _board_sans_la_derniere())

    offre = _offre_par_cle(engine, MANQUANTE)
    assert (offre.disparue_le, offre.lectures_sans_offre) == (None, 2)


def test_un_slug_n_en_capte_pas_un_autre_dont_il_est_le_prefixe(engine, entreprises, horloge):
    autre = ROBOTIQUE.replace("exemple-robotique", "exemple-robotique-labs").replace(
        "Exemple Robotique", "Atelier Labs"
    )
    depot = entreprises(ROBOTIQUE + autre)
    labs = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique-labs/jobs?content=true"
    board_labs = _json("greenhouse_board.json")
    board_labs["jobs"] = [
        dict(
            board_labs["jobs"][0],
            id=424242,
            title="Mécanicien du labo",
            company_name="Atelier Labs",
            absolute_url="https://job-boards.greenhouse.io/exemple-robotique-labs/jobs/424242",
        )
    ]
    horloge.avancer(timedelta(hours=2))
    client = ClientEnregistre(
        {GH: Reponse(200, _json("greenhouse_board.json")), labs: Reponse(200, board_labs)}
    )
    poller_entreprises_cibles(depot, engine, client, horloge)

    for _ in range(3):  # `exemple-robotique` perd une Offre, `exemple-robotique-labs` est en panne
        horloge.avancer(timedelta(hours=2))
        client = ClientEnregistre(
            {GH: Reponse(200, _board_sans_la_derniere()), labs: Reponse(500, None)}
        )
        poller_entreprises_cibles(depot, engine, client, horloge)

    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None
    de_labs = _offre_par_cle(engine, "greenhouse:exemple-robotique-labs:424242")
    assert (de_labs.disparue_le, de_labs.lectures_sans_offre) == (None, 0)


def test_un_board_smartrecruiters_vide_suspect_ne_fait_disparaitre_aucune_offre(
    engine, entreprises, horloge
):
    depot = entreprises(CONSEIL)
    page = Reponse(200, _json("smartrecruiters_board.json"))
    poller_entreprises_cibles(
        depot, engine, ClientEnregistre({SR_PAGE: page, **SR_DETAILS}), horloge
    )

    for _ in range(4):  # vide en France comme dans le monde : le board est suspect, pas absent
        horloge.avancer(timedelta(hours=2))
        vide = ClientEnregistre({SR_PAGE: SR_VIDE, SR_MONDE: SR_VIDE})
        poller_entreprises_cibles(depot, engine, vide, horloge)

    offre = _offre_par_cle(engine, "smartrecruiters:conseilexemple:602465370084639")
    assert (offre.disparue_le, offre.lectures_sans_offre) == (None, 0)


def test_la_disparition_suggere_l_abandon_d_une_candidature_prete_pas_d_une_envoyee(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))
    prete, envoyee = (
        _offre_par_cle(engine, f"greenhouse:exemple-robotique:{i}").id
        for i in (1083376959, 2106255280)
    )
    jour = dt.date(2026, 12, 7)
    with Session(engine) as session:
        for offre_id in (prete, envoyee):
            dossier = creer_candidature(session, depot, offre_id, jour).dossier
            depot.appliquer_transition(dossier, Transition(vers="prete", date=jour))
            if offre_id == envoyee:
                envoi = Envoi(date=jour, source="Greenhouse")
                depot.appliquer_transition(
                    dossier, Transition(vers="envoyee", date=jour, envoi=envoi)
                )
        session.commit()
    mettre_a_jour_cache(depot, engine)
    seule = _json("greenhouse_board.json")
    seule["jobs"] = seule["jobs"][2:]

    for _ in range(3):
        _lire(depot, engine, horloge, seule)

    with Session(engine) as session:
        (suggestion,) = lister_suggestions(session)
        dossier_prete = session.scalar(
            select(CandidatureEnCache.dossier).where(CandidatureEnCache.offre_id == prete)
        )
    assert (suggestion.type, suggestion.dossier) == ("abandon", dossier_prete)


def _suggestions_d_abandon(engine) -> list[tuple[str, str]]:
    with Session(engine) as session:
        lignes = session.scalars(select(SuggestionEnBase).where(SuggestionEnBase.type == "abandon"))
        return [(ligne.dossier, ligne.statut) for ligne in lignes]


def test_l_offre_qui_reapparait_rend_caduque_la_suggestion_d_abandon_en_attente(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _disparaitre(depot, engine, horloge)
    with Session(engine) as session:
        assert [s.type for s in lister_suggestions(session)] == ["abandon"]

    _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    with Session(engine) as session:
        assert lister_suggestions(session) == []
    assert [statut for _, statut in _suggestions_d_abandon(engine)] == ["caduque"]


def test_l_offre_qui_reapparait_ne_touche_pas_une_suggestion_deja_traitee(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _disparaitre(depot, engine, horloge)
    with Session(engine) as session:
        (suggestion,) = lister_suggestions(session)
        ecarter_suggestion(session, suggestion.id, horloge)
        session.commit()

    _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    assert [statut for _, statut in _suggestions_d_abandon(engine)] == ["ecartee"]


def test_une_suggestion_d_abandon_ecartee_n_est_jamais_reproposee_a_une_deuxieme_disparition(
    engine, entreprises, horloge
):
    depot = entreprises(ROBOTIQUE)
    _disparaitre(depot, engine, horloge)
    with Session(engine) as session:
        (suggestion,) = lister_suggestions(session)
        ecarter_suggestion(session, suggestion.id, horloge)
        session.commit()
    _lire(depot, engine, horloge, _json("greenhouse_board.json"))

    for _ in range(4):
        _lire(depot, engine, horloge, _board_sans_la_derniere())

    assert _offre_par_cle(engine, MANQUANTE).disparue_le is not None
    with Session(engine) as session:
        assert lister_suggestions(session) == []
    assert [statut for _, statut in _suggestions_d_abandon(engine)] == ["ecartee"]


def test_un_board_entierement_vide_ne_suggere_aucun_abandon(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE)
    _disparaitre(depot, engine, horloge, cle="greenhouse:exemple-robotique:1083376959")
    with Session(engine) as session:
        session.execute(delete(SuggestionEnBase))
        session.commit()

    for _ in range(5):
        _lire(depot, engine, horloge, {"jobs": []})

    with Session(engine) as session:
        assert lister_suggestions(session) == []


ROBOTIQUE_AVEC_ALIAS = ROBOTIQUE + "  alias: [Robotiqa, ExRobotique]\n"


def _vue_dans_une_alerte(engine, horloge, entreprise: str):
    with Session(engine) as session, session.begin():
        return enregistrer_offre(
            session,
            vue_le=horloge.maintenant(),
            source="Welcome to the Jungle",
            entreprise=entreprise,
            titre="Responsable Partenariats (H/F)",
            ville="Paris",
        )


def test_une_offre_d_alerte_sous_un_alias_rejoint_l_offre_du_polling(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE_AVEC_ALIAS)
    client = ClientEnregistre({GH: Reponse(200, _json("greenhouse_board.json"))})
    poller_entreprises_cibles(depot, engine, client, horloge)

    assert not _vue_dans_une_alerte(engine, horloge, "Robotiqa").creee


def test_un_alias_retire_du_fichier_est_oublie_au_polling_suivant(engine, entreprises, horloge):
    depot = entreprises(ROBOTIQUE_AVEC_ALIAS)
    client = ClientEnregistre({GH: Reponse(200, _json("greenhouse_board.json"))})
    poller_entreprises_cibles(depot, engine, client, horloge)

    def sans_alias(racine):  # L'utilisateur retire les alias, à la main
        (racine / "entreprises_cibles.yaml").write_text(ROBOTIQUE, encoding="utf-8")
        return ["entreprises_cibles.yaml"]

    depot.ecrire("Sans alias", sans_alias)
    horloge.avancer(timedelta(hours=2))
    poller_entreprises_cibles(depot, engine, client, horloge)

    assert _vue_dans_une_alerte(engine, horloge, "Robotiqa").creee


def test_les_alias_sont_relus_sans_attendre_le_polling(engine, entreprises, horloge):
    actualiser_alias(entreprises(ROBOTIQUE_AVEC_ALIAS), engine)

    with Session(engine) as session:
        assert sorted(session.scalars(select(AliasEntrepriseCible.alias))) == [
            "ExRobotique",
            "Exemple Robotique",
            "Robotiqa",
        ]


def test_un_depot_injoignable_garde_les_alias_connus(engine, entreprises, horloge):
    actualiser_alias(entreprises(ROBOTIQUE_AVEC_ALIAS), engine)

    class _DepotInjoignable:
        def entreprises_cibles(self):
            raise ConnectionError("Dépôt injoignable")

    actualiser_alias(_DepotInjoignable(), engine)  # type: ignore[arg-type]

    with Session(engine) as session:
        assert len(session.scalars(select(AliasEntrepriseCible)).all()) == 3
