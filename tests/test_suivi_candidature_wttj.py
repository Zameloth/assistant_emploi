"""Une URL WTTJ collée depuis le navigateur retrouve l'Offre venue d'une alerte, quelle que soit sa
forme (langue, schéma, casse, requête) : le cache des Candidatures la rattache par la clé de
Source, pas seulement par l'URL normalisée."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.fichiers import Envoi, OffreSuivie, SuiviCandidature
from assistant_emploi.suivi.cache import inscrire
from assistant_emploi.suivi.models import CandidatureEnCache

OFFRE = "https://welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris"


@pytest.mark.parametrize(
    "collee",
    [
        "https://www.welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris?q=a",
        "https://www.welcometothejungle.com/en/companies/acme-fictif/jobs/data-engineer_paris",
        "http://www.welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris",
        "https://www.welcometothejungle.com/fr/companies/ACME-Fictif/jobs/Data-Engineer_Paris",
    ],
)
def test_l_url_collee_retrouve_l_offre_wttj_de_l_alerte(engine, collee):
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session,
            vue_le=datetime(2026, 12, 7, tzinfo=UTC),
            source="wttj",
            entreprise="Acme Fictif",
            titre="Data Engineer",
            url=OFFRE + "?sp_ref=x",
        ).offre
        offre_id = offre.id
        inscrire(
            session,
            "Acme-Fictif_2026-12-08",
            SuiviCandidature(
                etat="envoyee",
                offre=OffreSuivie(
                    intitule="Data Engineer", entreprise="Acme Fictif", url=collee, source="wttj"
                ),
                envoi=Envoi(date=date(2026, 12, 8), source="wttj"),
            ),
        )

    with Session(engine) as session:
        assert session.get_one(CandidatureEnCache, "Acme-Fictif_2026-12-08").offre_id == offre_id
