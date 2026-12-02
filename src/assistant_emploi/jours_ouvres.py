"""Calcul des jours ouvrés français : hors week-ends et jours fériés (dont les mobiles)."""

from datetime import date, timedelta


def _paques(annee: int) -> date:
    """Dimanche de Pâques (algorithme de Meeus/Jones/Butcher, calendrier grégorien)."""
    a = annee % 19
    b, c = divmod(annee, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    mois, jour = divmod(h + ell - 7 * m + 114, 31)
    return date(annee, mois, jour + 1)


def _feries(annee: int) -> frozenset[date]:
    paques = _paques(annee)
    fixes = [(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)]
    mobiles = [paques + timedelta(days=jours) for jours in (1, 39, 50)]
    return frozenset([date(annee, m, j) for m, j in fixes] + mobiles)


def est_ferie(jour: date) -> bool:
    return jour in _feries(jour.year)


def est_jour_ouvre(jour: date) -> bool:
    return jour.weekday() < 5 and not est_ferie(jour)


def ajouter_jours_ouvres(depart: date, nombre: int) -> date:
    """Avance de `nombre` jours ouvrés (le jour de départ ne compte pas)."""
    jour = depart
    restant = nombre
    while restant > 0:
        jour += timedelta(days=1)
        if est_jour_ouvre(jour):
            restant -= 1
    return jour
