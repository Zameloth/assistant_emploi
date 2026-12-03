"""Les questions que le journal d'une Candidature sait répondre (réponse, Entretien, Relance)."""

import datetime as dt
from datetime import datetime

from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie, SuiviCandidature


def _suivi(*evenements: Evenement) -> SuiviCandidature:
    return SuiviCandidature(
        etat="envoyee",
        offre=OffreSuivie(intitule="Data Analyst", entreprise="Brumeval", source="LinkedIn"),
        envoi=Envoi(date=dt.date(2026, 11, 2), source="LinkedIn"),
        evenements=list(evenements),
    )


def _entretien(quand) -> Evenement:
    return Evenement(date=quand, type="entretien", type_entretien="rh")


def test_une_reponse_ou_un_entretien_est_une_reponse():
    assert not _suivi(Evenement(date=dt.date(2026, 11, 2), type="envoi")).a_une_reponse
    assert not _suivi(Evenement(date=dt.date(2026, 11, 3), type="accuse_reception")).a_une_reponse
    assert _suivi(Evenement(date=dt.date(2026, 11, 5), type="reponse")).a_une_reponse
    assert _suivi(_entretien(datetime(2026, 11, 20, 14))).a_une_reponse


def test_une_relance_au_journal_est_reperee():
    assert not _suivi().a_ete_relancee
    assert _suivi(Evenement(date=dt.date(2026, 11, 17), type="relance")).a_ete_relancee
