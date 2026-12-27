"""Le lecteur des alertes L'Oréal (`no-reply@tbjobalerts.com`), fonction pure.

La fixture est un `.eml` synthétique qui reprend la structure des emails réels : un lien par Offre
vers `careers.loreal.com/fr/emploi/<ville>/<slug>/3456/<id>`, dont le texte est le titre ; l'email
ne donne rien d'autre.
"""

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.loreal import lire_loreal
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "loreal"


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


def test_une_alerte_donne_ses_offres_avec_l_entreprise_fixee_et_la_ville_de_l_url():
    offres = lire_loreal(_message("alerte.eml")).offres

    assert offres == [
        OffreVue(
            titre="Data Analyst Marketing",
            entreprise="L'Oréal",
            lieu="Ville-Fictive",
            # Sans les paramètres de suivi du lien de l'email.
            url="https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst-marketing"
            "/3456/90000000001",
        ),
        OffreVue(
            titre="Chef de Projet Data H/F",
            entreprise="L'Oréal",
            lieu="Bourg-Exemple-Sur-Fictive",
            url="https://careers.loreal.com/fr/emploi/bourg-exemple-sur-fictive/chef-de-projet-data"
            "/3456/90000000002",
        ),
    ]


def test_un_email_sans_aucune_offre_leve_aucune_offre():
    message = replace(_message("alerte.eml"), corps_html="<p>Découvrez nos conseils.</p>")

    with pytest.raises(AucuneOffre):
        lire_loreal(message)


def test_une_offre_liee_deux_fois_n_est_lue_qu_une_fois():
    lien = "https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst/3456/90000000001?utm=1"
    html = f'<a href="{lien}"><img src="x.png"></a><a href="{lien}">Data Analyst</a>'
    html += f'<a href="{lien}">Voir l\'offre</a>'

    offres = lire_loreal(replace(_message("alerte.eml"), corps_html=html)).offres

    assert [o.titre for o in offres] == ["Data Analyst"]


def test_un_lien_generique_vers_l_offre_n_est_jamais_son_titre():
    lien = "https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst/3456/90000000001"
    html = f'<a href="{lien}">Voir l\'offre</a><a href="{lien}">Data Analyst</a>'
    html += f'<a href="{lien}">Postuler maintenant</a>'

    offres = lire_loreal(replace(_message("alerte.eml"), corps_html=html)).offres

    assert [o.titre for o in offres] == ["Data Analyst"]


def test_un_autre_tenant_du_moteur_de_carrieres_n_est_pas_une_offre():
    # Un autre moteur de carrières que celui de L'Oréal (autre tenant) n'est pas une Offre.
    html = '<a href="https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst/9999/1">X</a>'

    with pytest.raises(AucuneOffre):
        lire_loreal(replace(_message("alerte.eml"), corps_html=html))


@pytest.mark.parametrize(
    "generique",
    ["Voir l’offre", "Voir l'offre →", "VOIR L’OFFRE  »", "Postuler maintenant >", "Apply now!"],
)
def test_un_lien_generique_ecrit_autrement_n_est_pas_un_titre_non_plus(generique):
    lien = "https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst/3456/90000000001"
    html = f'<a href="{lien}">{generique}</a><a href="{lien}">Data Analyst</a>'

    offres = lire_loreal(replace(_message("alerte.eml"), corps_html=html)).offres

    assert [o.titre for o in offres] == ["Data Analyst"]


def test_une_offre_dont_le_seul_lien_est_generique_est_perdue_et_signalee_sans_contenu(caplog):
    generique = "https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst/3456/90000000009"
    html = (
        '<a href="https://careers.loreal.com/fr/emploi/ville-fictive/data-analyst/3456/90000000001">'
        f'Data Analyst</a><a href="{generique}">Voir l’offre →</a>'
    )

    with caplog.at_level(logging.WARNING):
        lues = lire_loreal(replace(_message("alerte.eml"), corps_html=html))

    assert [o.titre for o in lues.offres] == ["Data Analyst"]
    assert lues.ignorees == 1
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
        "Alerte L'Oréal : 1 Offre sans titre ignorée (lien générique seulement)"
    ]
