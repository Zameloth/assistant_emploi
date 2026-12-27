"""Le lecteur des alertes LinkedIn, fonction pure : un email stocké donne ses Offres vues.

Les fixtures sont des `.eml` synthétiques qui reprennent la structure HTML des alertes réelles
(cartes `data-test-id="job-card"`), avec les Offres du persona.
"""

from pathlib import Path

from assistant_emploi.collecte.alertes.lecteur import MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.linkedin import lire_linkedin
from assistant_emploi.collecte.vocabulaire import ChampsCollectes
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "linkedin"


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


def test_un_email_a_une_offre_donne_son_titre_son_entreprise_son_lieu_et_son_mode():
    (offre,) = lire_linkedin(_message("une_offre.eml")).offres

    assert offre == OffreVue(
        titre="Data Scientist junior (H/F)",
        entreprise="Lumen Analytics",
        lieu="Paris",
        url="https://www.linkedin.com/comm/jobs/view/4000000001/",
        collectes=ChampsCollectes(teletravail="hybride"),
        mentions=("recrutement_actif", "candidature_simplifiee"),
    )


def test_un_email_a_plus_de_30_offres_les_donne_toutes_dans_l_ordre():
    offres = lire_linkedin(_message("plus_de_30_offres.eml")).offres

    assert len(offres) == 32
    assert [o.url for o in offres] == [
        f"https://www.linkedin.com/comm/jobs/view/{4000000100 + k}/" for k in range(32)
    ]
    assert offres[1] == OffreVue(
        titre="Ingénieur Machine Learning – équipe 2",
        entreprise="Vectorielle Santé",
        lieu="Lyon",
        url="https://www.linkedin.com/comm/jobs/view/4000000101/",
        collectes=ChampsCollectes(teletravail="sur_site"),
        mentions=("candidature_simplifiee",),  # les anciens élèves ne sont pas gardés
    )
    assert (offres[2].lieu, offres[2].collectes.teletravail) == ("Île-de-France, France", "hybride")
    # Sans mode affiché, le télétravail reste inconnu ; une relation n'est pas une mention.
    assert (offres[3].lieu, offres[3].collectes.teletravail, offres[3].mentions) == (
        "Nantes",
        None,
        (),
    )
    assert offres[10].entreprise == "Fjord & Pixel"
