"""Le lecteur des alertes TotalEnergies (`careers-jobposting@mail02.totalenergies.com`), fonction
pure : un email stocké donne ses Offres vues et leur lien de suivi, sans aucune requête.

Les fixtures sont des `.eml` synthétiques qui reprennent la structure HTML des emails réels : une
phrase d'introduction, le titre de chaque Offre (un lien de suivi), « Cliquez ici pour consulter la
liste complète des offres », puis des liens de même forme (modification de l'alerte,
désabonnement…).
"""

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.totalenergies import lire_totalenergies
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "totalenergies"


def _message(nom: str = "une_offre", html: str | None = None) -> MessageAlerte:
    brut = analyser_eml(1, (FIXTURES / f"{nom}.eml").read_bytes(), None)
    assert brut.recu_le is not None
    message = MessageAlerte(
        expediteur=brut.expediteur,
        objet=brut.objet,
        recu_le=brut.recu_le,
        corps=brut.corps,
        corps_html=brut.corps_html,
    )
    return message if html is None else replace(message, corps_html=html)


def _offre(n: int, titre: str) -> OffreVue:
    return OffreVue(
        titre=titre,
        entreprise="TotalEnergies",
        lien_de_suivi=f"https://tracking.mailing.totalenergies.example.com/lnk/fixture{n:02d}",
    )


# Les listes complètes : aucun lien de gestion de l'alerte ni de désabonnement n'est rendu.
def test_une_alerte_a_une_offre_donne_son_titre_et_son_lien():
    lues = lire_totalenergies(_message("une_offre"))

    assert lues.offres == [_offre(1, "Data Scientist H/F")]
    assert lues.ignorees == 0


def test_une_alerte_a_plusieurs_offres_les_donne_toutes():
    lues = lire_totalenergies(_message("plusieurs_offres"))

    assert lues.offres == [
        _offre(1, "Data Scientist H/F"),
        _offre(2, "Ingénieur IA & Machine Learning - Débutant H/F"),
        _offre(3, "STAGE - Vision par ordinateur H/F"),
    ]
    assert lues.ignorees == 0


INTRODUCTION = (
    "<p>L'offre suivante correspond à l’alerte de recherche d'emploi que vous avez "
    "<a href='https://x.example.com/alerte'>mise en place</a> :</p>"
)
FIN = "<p>Cliquez <a href='https://x.example.com/liste'>ici</a> pour\nconsulter la liste.</p>"
GESTION = "<p>Pour modifier cette alerte cliquez <a href='https://x.example.com/gerer'>ici.</a></p>"
VALIDE = "<a href='https://x.example.com/1'>Data Analyst H/F</a>"


def test_un_lien_dans_la_phrase_d_un_repere_n_est_pas_une_offre():
    lues = lire_totalenergies(_message(html=INTRODUCTION + VALIDE + FIN + GESTION))

    assert [o.lien_de_suivi for o in lues.offres] == ["https://x.example.com/1"]


@pytest.mark.parametrize(
    "lien", ["<a href='https://x.example.com/2'><img src='x.png'></a>", "<a>Data Engineer H/F</a>"]
)
def test_un_lien_sans_titre_ou_sans_adresse_est_ignore_et_signale_sans_contenu(lien, caplog):
    with caplog.at_level(logging.WARNING):
        lues = lire_totalenergies(_message(html=INTRODUCTION + VALIDE + lien + FIN))

    assert [o.titre for o in lues.offres] == ["Data Analyst H/F"]
    assert lues.ignorees == 1
    assert [r.getMessage() for r in caplog.records] == [
        "Alerte TotalEnergies : 1 carte(s) ignorée(s) (titre ou lien illisible)"
    ]


@pytest.mark.parametrize(
    "html",
    [
        "",
        INTRODUCTION + FIN + GESTION,
        # Un repère manque : rien ne distingue plus une Offre d'un lien de gestion.
        VALIDE + FIN + GESTION,
        INTRODUCTION + VALIDE + GESTION,
    ],
)
def test_un_email_sans_offre_entre_ses_deux_reperes_leve_aucune_offre(html):
    with pytest.raises(AucuneOffre):
        lire_totalenergies(_message(html=html))
