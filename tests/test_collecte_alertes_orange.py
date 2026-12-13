"""Le lecteur des alertes Orange (`jobs@careeralert.orange.com`), fonction pure : un email stocké
donne ses Offres vues, sans aucune requête.

La fixture est un `.eml` synthétique qui reprend la structure HTML des emails réels : une carte par
Offre, avec son titre (lien SendGrid), sa référence `IOS-AAAA-NNNN` et son lieu (`VILLE,PAYS`).
"""

from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.orange import lire_orange
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "orange"


def _message(nom: str) -> MessageAlerte:
    brut = analyser_eml(1, (FIXTURES / nom).read_bytes(), None)
    assert brut.recu_le is not None
    return MessageAlerte(
        expediteur=brut.expediteur,
        objet=brut.objet,
        recu_le=brut.recu_le,
        corps=brut.corps,
        corps_html=brut.corps_html,
    )


def test_une_alerte_donne_ses_offres_avec_l_url_construite_de_la_reference():
    offres = lire_orange(_message("alerte.eml"))

    assert offres == [
        OffreVue(
            titre="Data Engineer Senior F/H",
            entreprise="Orange",
            lieu="VILLEFICTIVE,FRANCE",
            url="https://orange.jobs/fr/fr/job/IOS-2026-9001",
        ),
        OffreVue(
            titre="Ingénieur Machine Learning F/H",
            entreprise="Orange",
            lieu="BOURG-EXEMPLE,FRANCE",
            url="https://orange.jobs/fr/fr/job/IOS-2026-9002",
        ),
        OffreVue(
            titre="Data Analyst F/H",
            entreprise="Orange",
            lieu="PARIS 2E ARRONDISSEMENT,FRANCE",
            url="https://orange.jobs/fr/fr/job/IOS-2026-9003",
        ),
    ]


def test_un_email_sans_aucune_carte_leve_aucune_offre():
    message = replace(_message("alerte.eml"), corps_html="<p>Découvrez nos conseils.</p>")

    with pytest.raises(AucuneOffre):
        lire_orange(message)
