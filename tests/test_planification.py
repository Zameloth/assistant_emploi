from datetime import datetime, time, timedelta

import pytest
from croniter import croniter

from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.worker.planification import (
    TACHES_PLANIFIEES,
    FenetreDeSauvegardeError,
    verifier_hors_fenetre_de_sauvegarde,
)

DEBUT_FENETRE = time(3, 45)
FIN_FENETRE = time(4, 15)


def _declenchements(cron: str, debut: datetime, fin: datetime):
    iterateur = croniter(cron, debut - timedelta(seconds=1))
    while (instant := iterateur.get_next(datetime)) < fin:
        yield instant.astimezone(PARIS)


def test_il_y_a_au_moins_une_tache_planifiee():
    assert TACHES_PLANIFIEES


@pytest.mark.parametrize("tache", TACHES_PLANIFIEES, ids=lambda t: t.nom)
def test_aucune_tache_planifiee_ne_se_declenche_pendant_la_sauvegarde(tache):
    # Une année entière en heure de Paris, changements d'heure d'octobre et de mars compris.
    debut = datetime(2026, 1, 1, tzinfo=PARIS)
    fin = datetime(2027, 1, 1, tzinfo=PARIS)

    interdits = [
        instant
        for instant in _declenchements(tache.cron, debut, fin)
        if DEBUT_FENETRE <= instant.time() <= FIN_FENETRE
    ]

    assert interdits == []


def test_une_tache_qui_se_declenche_dans_la_fenetre_est_refusee():
    with pytest.raises(FenetreDeSauvegardeError):
        verifier_hors_fenetre_de_sauvegarde("*/5 * * * *")
    with pytest.raises(FenetreDeSauvegardeError):
        verifier_hors_fenetre_de_sauvegarde("45 3 * * *")
    with pytest.raises(FenetreDeSauvegardeError):
        verifier_hors_fenetre_de_sauvegarde("15 4 * * *")


def test_une_tache_hors_de_la_fenetre_est_acceptee():
    verifier_hors_fenetre_de_sauvegarde("44 3 * * *")
    verifier_hors_fenetre_de_sauvegarde("16 4 * * *")
    verifier_hors_fenetre_de_sauvegarde("0 8-20/2 * * *")


def test_la_verification_couvre_l_annee_courante_et_la_suivante():
    # Le 29 février n'existe qu'en 2028 : visible depuis 2027 (2027 et 2028), pas depuis 2025.
    cron = "45 3 29 2 *"

    verifier_hors_fenetre_de_sauvegarde(cron, HorlogeReglable(datetime(2025, 6, 1, tzinfo=PARIS)))
    with pytest.raises(FenetreDeSauvegardeError):
        verifier_hors_fenetre_de_sauvegarde(
            cron, HorlogeReglable(datetime(2027, 6, 1, tzinfo=PARIS))
        )


def test_la_reprise_des_travaux_n_est_coupee_qu_autour_de_la_sauvegarde():
    crons = [t.cron for t in TACHES_PLANIFIEES if t.nom.startswith("reprise_travaux_abandonnes")]
    jour = datetime(2026, 12, 2, tzinfo=PARIS)

    heures = {
        i.strftime("%H:%M")
        for cron in crons
        for i in _declenchements(cron, jour, jour + timedelta(days=1))
    }

    assert {"03:42", "04:17", "02:57", "05:02"} <= heures
    assert not {"03:47", "04:02", "04:12"} & heures


def test_le_cache_des_candidatures_suit_le_depot_toutes_les_5_minutes_hors_sauvegarde():
    debut = datetime(2026, 6, 1, tzinfo=PARIS)
    fin = debut + timedelta(days=1)
    instants = sorted(
        instant
        for tache in TACHES_PLANIFIEES
        if tache.nom.startswith("cache_candidatures")
        for instant in _declenchements(tache.cron, debut, fin)
    )

    ecarts = [b - a for a, b in zip(instants, instants[1:], strict=False)]
    assert instants
    assert max(ecarts) <= timedelta(minutes=35)  # la fenêtre de sauvegarde seulement
    assert sorted(ecarts)[-2] <= timedelta(minutes=5)
