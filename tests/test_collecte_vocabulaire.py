"""Le vocabulaire partagé : libellés et règle « une valeur connue l'emporte »."""

from assistant_emploi.collecte.vocabulaire import ChampsCollectes, libelle


def test_le_libelle_d_une_valeur_du_vocabulaire_est_lisible():
    assert [libelle(v) for v in ("full_remote", "contrat_pro", "cdi")] == [
        "full remote",
        "contrat pro",
        "cdi",
    ]


def test_une_valeur_connue_l_emporte_et_l_inconnu_est_comble():
    connus = ChampsCollectes(contrat="cdi")

    complets = connus.completer(ChampsCollectes(contrat="cdd", teletravail="hybride"))

    assert complets == ChampsCollectes("cdi", "hybride")


def test_un_champ_inconnu_des_deux_cotes_reste_inconnu():
    assert ChampsCollectes().completer(ChampsCollectes()) == ChampsCollectes(None, None)
