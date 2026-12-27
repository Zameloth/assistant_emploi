"""Le lecteur des alertes Indeed, fonction pure : un email stocké donne ses Offres vues.

Les fixtures sont des `.eml` synthétiques qui reprennent la structure HTML des alertes réelles
(un `<h2>` dont le lien `rc/clk/dl?jk=` porte le titre, puis des `<p>` : entreprise, lieu,
salaire, mentions, ancienneté), avec les Offres du persona.
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.indeed import lire_indeed
from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "indeed"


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


def test_un_email_a_une_offre_donne_son_titre_son_entreprise_son_lieu_et_son_url_sans_suivi():
    (offre,) = lire_indeed(_message("une_offre.eml")).offres

    assert (offre.titre, offre.entreprise, offre.lieu) == (
        "Data Scientist junior (H/F)",
        "Lumen Analytics",
        "Paris (75)",
    )
    assert offre.url == "https://fr.indeed.com/viewjob?jk=a1b2c3d4e5f60001"


def test_la_candidature_simplifiee_est_une_mention_et_l_employeur_reactif_est_ignore():
    (offre,) = lire_indeed(_message("une_offre.eml")).offres

    assert offre.mentions == ("candidature_simplifiee",)


def test_l_anciennete_donne_une_date_de_publication_approximative_depuis_la_date_du_message():
    offres = lire_indeed(_message("plusieurs_offres.eml")).offres  # reçu le 8 décembre 2026

    assert [(o.titre, o.publiee_le) for o in offres] == [
        ("Ingénieur Machine Learning", date(2026, 12, 8)),  # « Publié à l'instant »
        ("Data Engineer (H/F)", date(2026, 12, 7)),  # « il y a 1 jour »
        ("Statisticien", date(2026, 11, 8)),  # « il y a plus de 30 jours » : au plus tard
    ]


def test_les_offres_sponsorisees_sont_ecartees_et_le_salaire_n_est_pas_un_lieu():
    offres = lire_indeed(_message("plusieurs_offres.eml")).offres

    assert [o.titre for o in offres] == [
        "Ingénieur Machine Learning",
        "Data Engineer (H/F)",
        "Statisticien",
    ]  # « Analyste données confirmé » est un lien `pagead/clk`, sans `jk`
    assert offres[0] == OffreVue(
        titre="Ingénieur Machine Learning",
        entreprise="Vectorielle Santé",
        lieu="Lyon 3e (69)",
        url="https://fr.indeed.com/viewjob?jk=a1b2c3d4e5f60101",
        publiee_le=date(2026, 12, 8),
    )


def _message_html(corps_html: str) -> MessageAlerte:
    return MessageAlerte(
        expediteur="donotreply@jobalert.indeed.com",
        objet="Alerte",
        recu_le=datetime(2026, 12, 8, 8, 0, tzinfo=UTC),
        corps=None,
        corps_html=corps_html,
    )


def test_un_email_de_seules_sponsorisees_est_reconnu_et_ne_donne_aucune_offre():
    assert lire_indeed(_message("que_des_sponsorisees.eml")).offres == []


def test_un_email_sans_aucune_carte_indeed_leve_aucune_offre():
    with pytest.raises(AucuneOffre):
        lire_indeed(_message_html("<html><body><h2>Un nouveau gabarit</h2></body></html>"))


def test_un_lien_hors_d_indeed_ne_fait_pas_une_carte():
    html = (
        '<h2><a href="https://exemple.test/rc/clk/dl?jk=abc123">Titre</a></h2>'
        "<p>Entreprise</p><p>Paris (75)</p><p>il y a 1 jour</p>"
    )

    with pytest.raises(AucuneOffre):
        lire_indeed(_message_html(html))


def test_une_carte_sans_entreprise_ni_lieu_nomme_son_jk():
    html = '<h2><a href="https://fr.indeed.com/rc/clk/dl?jk=abc123">Titre</a></h2><p>Seul</p>'

    with pytest.raises(ValueError, match="abc123"):
        lire_indeed(_message_html(html))


def test_le_pied_de_l_email_n_est_pas_lu_comme_la_fin_de_la_derniere_carte():
    html = (
        '<h2><a href="https://fr.indeed.com/rc/clk/dl?jk=abc123">Titre</a></h2>'
        "<p>Entreprise</p><p>Paris (75)</p><p>il y a 1 jour</p>"
        "<p>Candidature simplifiée</p><p>il y a 9 jours</p>"
    )

    (offre,) = lire_indeed(_message_html(html)).offres

    assert offre.mentions == ()
    assert offre.publiee_le == date(2026, 12, 7)


def test_la_date_de_publication_est_comptee_a_paris_pour_un_email_recu_tard_en_utc():
    # 23 h 30 UTC le 7 décembre, c'est déjà le 8 à Paris.
    html = (
        '<h2><a href="https://fr.indeed.com/rc/clk/dl?jk=abc123">Titre</a></h2>'
        "<p>Entreprise</p><p>Paris (75)</p><p>il y a 3 jours</p>"
    )
    message = replace(_message_html(html), recu_le=datetime(2026, 12, 7, 23, 30, tzinfo=UTC))

    (offre,) = lire_indeed(message).offres

    assert offre.publiee_le == date(2026, 12, 5)


def test_un_lien_rc_clk_sans_jk_est_signale_au_journal(caplog):
    html = (
        '<h2><a href="https://fr.indeed.com/rc/clk/dl?from=ja">Sans identifiant</a></h2>'
        '<h2><a href="https://fr.indeed.com/pagead/clk/dl?ad=x">Sponsorisée</a></h2>'
    )

    with caplog.at_level("WARNING"):
        lues = lire_indeed(_message_html(html))

    # La sponsorisée suffit à « reconnaître » l'email.
    assert (lues.offres, lues.ignorees) == ([], 1)
    assert "sans jk" in caplog.text
