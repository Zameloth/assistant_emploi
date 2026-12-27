"""Le lecteur des alertes Orange (`jobs@careeralert.orange.com`), fonction pure : un email stocké
donne ses Offres vues, sans aucune requête.

La fixture est un `.eml` synthétique qui reprend la structure HTML des emails réels : une carte par
Offre, avec son titre (lien SendGrid), sa référence `IOS-AAAA-NNNN` et son lieu (`VILLE,PAYS`).
"""

import logging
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
    offres = lire_orange(_message("alerte.eml")).offres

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


def _carte(contenu_reference: str, titre: str = "Data Engineer F/H") -> str:
    return (
        f"<a href='https://x.example.com/c'>{titre}</a>"
        f"<span class='js-job-id'>{contenu_reference}</span> "
        "<span class='js-job-location'>VILLEFICTIVE,FRANCE</span>"
    )


@pytest.mark.parametrize(
    "carte_invalide",
    [
        # La référence dans un lien : son texte part dans le titre, la référence reste vide.
        "<a href='https://x.example.com/c'><span class='js-job-id'>IOS-2026-1</span></a>"
        "<span class='js-job-location'>VILLEFICTIVE,FRANCE</span>",
        _carte("Réf. <b>IOS-2026-1</b>"),
        _carte("N/A"),
        _carte("IOS-2026-1", titre=""),
    ],
)
def test_une_carte_sans_reference_ou_titre_valide_est_ecartee_et_signalee_sans_contenu(
    carte_invalide, caplog
):
    html = _carte("IOS-2026-7001", "Data Analyst F/H") + carte_invalide

    with caplog.at_level(logging.WARNING):
        lues = lire_orange(replace(_message("alerte.eml"), corps_html=html))

    assert [(o.titre, o.url) for o in lues.offres] == [
        ("Data Analyst F/H", "https://orange.jobs/fr/fr/job/IOS-2026-7001")
    ]
    assert lues.ignorees == 1
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
        "Alerte Orange : 1 carte ignorée (référence ou titre illisible)"
    ]


def test_un_email_dont_aucune_carte_est_lisible_leve_aucune_offre():
    html = _carte("Réf. <b>IOS-2026-1</b>")

    with pytest.raises(AucuneOffre):
        lire_orange(replace(_message("alerte.eml"), corps_html=html))


@pytest.mark.parametrize("ecrite", ["ios-2026-7001", "IOS-2026-7001/x", " IOS-2026-7001 "])
def test_l_url_est_construite_de_la_reference_validee(ecrite):
    html = _carte(ecrite)

    (offre,) = lire_orange(replace(_message("alerte.eml"), corps_html=html)).offres

    assert offre.url == "https://orange.jobs/fr/fr/job/IOS-2026-7001"
