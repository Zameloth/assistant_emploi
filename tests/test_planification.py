from datetime import datetime, time, timedelta

import pytest
from croniter import croniter

from assistant_emploi.horloge import PARIS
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
