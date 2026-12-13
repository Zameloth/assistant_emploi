"""Le lecteur des alertes Indeed, fonction pure : un email stocké donne ses Offres vues.

Les fixtures sont des `.eml` synthétiques qui reprennent la structure HTML des alertes réelles
(un `<h2>` dont le lien `rc/clk/dl?jk=` porte le titre, puis des `<p>` : entreprise, lieu,
salaire, mentions, ancienneté), avec les Offres du persona.
"""

from datetime import date
from pathlib import Path

from assistant_emploi.collecte.alertes.indeed import lire_indeed
from assistant_emploi.collecte.alertes.lecteur import MessageAlerte, OffreVue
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
    (offre,) = lire_indeed(_message("une_offre.eml"))

    assert (offre.titre, offre.entreprise, offre.lieu) == (
        "Data Scientist junior (H/F)",
        "Lumen Analytics",
        "Paris (75)",
    )
    assert offre.url == "https://fr.indeed.com/viewjob?jk=a1b2c3d4e5f60001"


def test_la_candidature_simplifiee_est_une_mention_et_l_employeur_reactif_est_ignore():
    (offre,) = lire_indeed(_message("une_offre.eml"))

    assert offre.mentions == ("candidature_simplifiee",)


def test_l_anciennete_donne_une_date_de_publication_approximative_depuis_la_date_du_message():
    offres = lire_indeed(_message("plusieurs_offres.eml"))  # reçu le 8 décembre 2026

    assert [(o.titre, o.publiee_vers) for o in offres] == [
        ("Ingénieur Machine Learning", date(2026, 12, 8)),  # « Publié à l'instant »
        ("Data Engineer (H/F)", date(2026, 12, 7)),  # « il y a 1 jour »
        ("Statisticien", date(2026, 11, 8)),  # « il y a plus de 30 jours » : au plus tard
    ]


def test_les_offres_sponsorisees_sont_ecartees_et_le_salaire_n_est_pas_un_lieu():
    offres = lire_indeed(_message("plusieurs_offres.eml"))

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
        publiee_vers=date(2026, 12, 8),
    )
