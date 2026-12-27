"""Le lecteur des alertes Thales (`opportunities@careeralerts.thalesgroup.com`), fonction pure : un
email stocké donne ses Offres vues et leur lien de suivi, sans aucune requête.

La fixture est un `.eml` synthétique qui reprend la structure HTML des emails réels : cinq cartes,
avec leur titre (lien SendGrid), leur lieu (`Ville, Département, code postal`) et un lien
« Postuler », puis des liens de pied d'email.
"""

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.thales import lire_thales
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURE = Path(__file__).parent / "fixtures" / "alertes" / "thales" / "alerte.eml"


def _message(html: str | None = None) -> MessageAlerte:
    brut = analyser_eml(1, FIXTURE.read_bytes(), None)
    assert brut.recu_le is not None
    message = MessageAlerte(
        expediteur=brut.expediteur,
        objet=brut.objet,
        recu_le=brut.recu_le,
        corps=brut.corps,
        corps_html=brut.corps_html,
    )
    return message if html is None else replace(message, corps_html=html)


def _offre(n: int, titre: str, lieu: str) -> OffreVue:
    return OffreVue(
        titre=titre,
        entreprise="Thales",
        lieu=lieu,
        lien_de_suivi=f"https://u00000000.ct.sendgrid.example.com/ls/click?upn=fixture{n:02d}",
    )


def test_une_alerte_donne_ses_offres_avec_le_lien_de_leur_titre():
    # Ni les liens « Postuler », ni ceux de l'en-tête et du pied d'email (désabonnement).
    lues = lire_thales(_message())

    assert lues.offres == [
        _offre(1, "Data Scientist F/H", "Ville-Fictive, Yvelines, 78000"),
        _offre(2, "Ingénieur IA & Machine Learning F/H", "Bourg-Exemple, Gironde, 33000"),
        _offre(3, "Ingénieur Vision par ordinateur F/H", "Paris, Paris, 75008"),
        _offre(4, "Chercheur en apprentissage automatique F/H", "Ville-Fictive, Yvelines, 78000"),
        _offre(5, "Data Scientist F/H", "Ville-Fictive, Yvelines, 78000"),
    ]
    assert lues.ignorees == 0


def _carte(lien_du_titre: str) -> str:
    return (
        f"{lien_du_titre}<span class='js-job-location'>Ville-Fictive, Yvelines, 78000</span>"
        "<a href='https://x.example.com/postuler'>Postuler</a>"
    )


VALIDE = _carte("<a href='https://x.example.com/1'>Data Analyst F/H</a>")


@pytest.mark.parametrize(
    "lien_du_titre",
    [
        "",  # sans lien : celui de la carte précédente (« Postuler ») n'est pas le sien
        "<a href='https://x.example.com/2'><img src='x.png'></a>",
        "<a>Data Engineer F/H</a>",
    ],
)
def test_une_carte_sans_titre_ou_sans_lien_est_ignoree_et_signalee_sans_contenu(
    lien_du_titre, caplog
):
    with caplog.at_level(logging.WARNING):
        lues = lire_thales(_message(VALIDE + _carte(lien_du_titre)))

    assert [(o.titre, o.lien_de_suivi) for o in lues.offres] == [
        ("Data Analyst F/H", "https://x.example.com/1")
    ]
    assert lues.ignorees == 1
    assert [r.getMessage() for r in caplog.records] == [
        "Alerte Thales : 1 carte(s) ignorée(s) (titre ou lien illisible)"
    ]


@pytest.mark.parametrize("html", ["<p>Découvrez nos métiers.</p>", _carte("")])
def test_un_email_sans_carte_lisible_leve_aucune_offre(html):
    with pytest.raises(AucuneOffre):
        lire_thales(_message(html))
