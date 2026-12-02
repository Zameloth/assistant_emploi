from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from assistant_emploi.horloge import HorlogeReelle, HorlogeReglable

PARIS = ZoneInfo("Europe/Paris")


def test_l_horloge_reelle_donne_l_heure_de_paris():
    avant = datetime.now(PARIS)

    maintenant = HorlogeReelle().maintenant()

    assert maintenant.tzinfo is not None
    assert maintenant.utcoffset() == avant.utcoffset()
    assert avant <= maintenant <= avant + timedelta(seconds=5)


def test_l_horloge_reglable_reste_a_l_heure_donnee():
    horloge = HorlogeReglable(datetime(2026, 12, 2, 9, 30, tzinfo=PARIS))

    assert horloge.maintenant() == datetime(2026, 12, 2, 9, 30, tzinfo=PARIS)
    assert horloge.aujourd_hui().isoformat() == "2026-12-02"


def test_l_horloge_reglable_avance_et_se_regle():
    horloge = HorlogeReglable(datetime(2026, 12, 2, 9, 30, tzinfo=PARIS))

    horloge.avancer(timedelta(hours=20))
    assert horloge.maintenant() == datetime(2026, 12, 3, 5, 30, tzinfo=PARIS)

    horloge.regler(datetime(2027, 1, 4, 8, 0, tzinfo=PARIS))
    assert horloge.aujourd_hui().isoformat() == "2027-01-04"


def test_l_horloge_reglable_refuse_une_date_sans_fuseau():
    import pytest

    with pytest.raises(ValueError):
        HorlogeReglable(datetime(2026, 12, 2, 9, 30))
