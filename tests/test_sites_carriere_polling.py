"""Polling des Entreprises cibles à endpoint de site carrière : seules les nouvelles Offres sont
détaillées, la lecture s'arrête aux Offres connues, un hôte qui bloque est arrêté et compté.

Le seam est `poller_entreprises_cibles`, sur le Dépôt emploi factice, une base migrée, l'horloge
réglable et un transport HTTP qui rejoue des réponses réelles nettoyées.
"""

import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sites_carriere_support import (
    ROBOTS_WORKDAY,
    TransportEnregistre,
    client_poli,
    corps,
    json_enregistre,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.polling import poller_entreprises_cibles
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase
from assistant_emploi.collecte.sites_carriere.workday import WorkdayCxs
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.exploitation.entreprises_cibles import (
    compter_hotes_bloques,
    etats_entreprises_cibles,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HOTE = "helios.wd3.myworkdayjobs.com"
CXS = f"https://{HOTE}/wday/cxs/helios/Carrieres"
FRANCE = "f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0"
URL_CONFIG = f"{CXS}/jobs?searchText=data&locationCountry={FRANCE}"
DETAIL = f"{CXS}/job/Lyon/Data-Scientist---Vision-embarque-H-F_R0900001-1"
LE_19_DECEMBRE = datetime(2026, 12, 19, 10, 0, tzinfo=PARIS)

HELIOS = f"""\
- nom: Groupe Hélios
  acces:
    type: site_carriere
    format: workday_cxs
    url: {URL_CONFIG}
  ajout: manuel
- nom: Mutuelle Boréale
  acces:
    type: site_carriere
    format: rss
    url: https://carrieres.example.com/boreale/offres.rss
  ajout: manuel
"""


def _page(offset: int) -> tuple[str, str, str]:
    return (
        "POST",
        f"{CXS}/jobs",
        corps(
            appliedFacets={"locationCountry": [FRANCE]}, limit=2, offset=offset, searchText="data"
        ),
    )


@pytest.fixture
def depot(tmp_path):
    persona = shutil.copytree(PERSONA, tmp_path / "persona")
    (persona / "entreprises_cibles.yaml").write_text(HELIOS, encoding="utf-8")
    return depot_factice(persona, tmp_path / "depot")


@pytest.fixture
def horloge():
    return HorlogeReglable(LE_19_DECEMBRE)


def _transport(autres: dict | None = None) -> TransportEnregistre:
    return TransportEnregistre(
        {
            _page(0): json_enregistre("workday_liste_p1.json"),
            _page(2): json_enregistre("workday_liste_p2.json"),
            ("GET", DETAIL): json_enregistre("workday_detail.json"),
            **(autres or {}),
        },
        robots={HOTE: ROBOTS_WORKDAY},
    )


def _poller(depot, engine, horloge, transport, en_file=None):
    workday = WorkdayCxs(client_poli(transport, BlocagesEnBase(engine)), taille_page=2)
    return poller_entreprises_cibles(
        depot,
        engine,
        ClientEnregistre({}),
        horloge,
        mettre_en_file=(en_file.extend if en_file is not None else lambda _: None),
        sites={"workday_cxs": workday},
    )


def _deja_connues(engine, horloge, *ids: str) -> None:
    """Les Offres du board que l'assistant a déjà (un polling précédent)."""
    with Session(engine) as session, session.begin():
        for identifiant in ids:
            enregistrer_offre(
                session,
                vue_le=horloge.maintenant() - timedelta(days=3),
                source="workday",
                entreprise="Groupe Hélios",
                titre=f"Offre {identifiant}",
                ville="Grenoble",
                cle_ats=f"workday:helios:{identifiant}",
            )


def test_seules_les_nouvelles_offres_sont_detaillees_et_enregistrees(engine, depot, horloge):
    _deja_connues(engine, horloge, "R0900002-2", "R0900003-1", "R0900004-1")
    transport = _transport()
    en_file: list[int] = []

    resultat = _poller(depot, engine, horloge, transport, en_file)

    assert transport.appels("GET") == [DETAIL]
    assert len(resultat.nouvelles) == 1 and en_file == resultat.nouvelles
    with Session(engine) as session:
        offre = session.get_one(OffreCanonique, resultat.nouvelles[0])
        assert offre.cle_ats == "workday:helios:R0900001-1"
        assert (offre.entreprise, offre.titre, offre.ville) == (
            "Groupe Hélios",
            "Data Scientist - Vision embarquée (H/F)",
            "Lyon",
        )
        apparition = offre.apparitions[0]
        assert apparition.source == "workday"
        assert "Entraîner des modèles" in apparition.texte
        assert apparition.publiee_le == datetime(2026, 12, 18).date()
        revue = session.scalar(
            select(OffreCanonique).where(OffreCanonique.cle_ats == "workday:helios:R0900002-2")
        )
        assert revue.derniere_vue_le.date() == LE_19_DECEMBRE.date()  # repoussée : toujours publiée


def test_un_second_polling_s_arrete_a_la_premiere_page_connue(engine, depot, horloge):
    _deja_connues(engine, horloge, "R0900002-2", "R0900003-1", "R0900004-1")
    _poller(depot, engine, horloge, _transport())
    transport = _transport()

    horloge.avancer(timedelta(hours=2))
    resultat = _poller(depot, engine, horloge, transport)

    assert resultat.nouvelles == []
    assert transport.appels() == [f"{CXS}/jobs"]  # une page, aucun détail


def test_l_etat_du_board_est_tenu_et_le_format_sans_lecteur_est_ignore(engine, depot, horloge):
    _deja_connues(engine, horloge, "R0900002-2", "R0900003-1", "R0900004-1")

    _poller(depot, engine, horloge, _transport())

    with Session(engine) as session:
        etats = etats_entreprises_cibles(session, horloge)
    assert [(e.nom, e.ats, e.slug, e.erreur, e.cassee) for e in etats] == [
        ("Groupe Hélios", "workday", "helios", None, False)
    ]


def test_un_hote_qui_bloque_est_arrete_et_compte_par_l_exploitation(engine, depot, horloge):
    transport = _transport({_page(0): Reponse(429, None, {"Retry-After": "120"}, "")})

    resultat = _poller(depot, engine, horloge, transport)

    assert resultat.nouvelles == []
    with Session(engine) as session:
        assert compter_hotes_bloques(session) == 1
        (etat,) = etats_entreprises_cibles(session, horloge)
    assert "bloqué" in etat.erreur and not etat.cassee

    horloge.avancer(timedelta(hours=2))
    suivant = _transport()
    _poller(depot, engine, horloge, suivant)

    assert suivant.requetes == []  # ni robots.txt, ni liste : aucune nouvelle tentative
    assert transport.appels() == [f"{CXS}/jobs"]


def test_un_chemin_interdit_par_le_robots_txt_laisse_le_board_en_erreur(engine, depot, horloge):
    transport = TransportEnregistre({}, robots={HOTE: "User-agent: *\nDisallow: /wday/cxs/\n"})

    _poller(depot, engine, horloge, transport)

    assert transport.appels() == []
    with Session(engine) as session:
        (etat,) = etats_entreprises_cibles(session, horloge)
        assert compter_hotes_bloques(session) == 0
    assert "robots.txt" in etat.erreur


def test_une_liste_lue_en_partie_ne_compte_aucune_absence(engine, depot, horloge):
    # Une Offre du board, plus listée : la liste s'arrête à la première page connue, elle ne
    # prouve donc pas son absence.
    _deja_connues(engine, horloge, "R0900001-1", "R0900002-2", "R0900099-1")
    with Session(engine) as session, session.begin():
        ancienne = session.scalar(
            select(OffreCanonique).where(OffreCanonique.cle_ats == "workday:helios:R0900099-1")
        )
        ancienne.lectures_sans_offre = 0

    for _ in range(4):
        _poller(depot, engine, horloge, _transport())
        horloge.avancer(timedelta(hours=2))

    with Session(engine) as session:
        ancienne = session.scalar(
            select(OffreCanonique).where(OffreCanonique.cle_ats == "workday:helios:R0900099-1")
        )
        assert ancienne.lectures_sans_offre == 0 and ancienne.disparue_le is None


def test_une_liste_lue_en_entier_compte_les_absences(engine, depot, horloge):
    _deja_connues(engine, horloge, "R0900002-2", "R0900003-1", "R0900004-1", "R0900099-1")
    with Session(engine) as session, session.begin():
        ancienne = session.scalar(
            select(OffreCanonique).where(OffreCanonique.cle_ats == "workday:helios:R0900099-1")
        )
        ancienne.lectures_sans_offre = 0

    _poller(depot, engine, horloge, _transport())  # R0900001-1 est nouvelle : tout est lu

    with Session(engine) as session:
        ancienne = session.scalar(
            select(OffreCanonique).where(OffreCanonique.cle_ats == "workday:helios:R0900099-1")
        )
        assert ancienne.lectures_sans_offre == 1
