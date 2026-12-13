"""Le lecteur des alertes HelloWork, fonction pure : un email stocké donne ses Offres vues, avec le
lien de suivi de chacune (résolu ensuite par `LiensDeSuivi`, jamais par le lecteur).

Les fixtures sont des `.eml` synthétiques qui reprennent la structure HTML des emails réels
(cartes `bg-dark-cards`, étiquettes `bg-dark-tags` : lieu, contrat, salaire s'il est affiché) ;
`alerte@` (alertes) et `notification@` (recommandations sur le profil) ont le même gabarit.
"""

from pathlib import Path

from assistant_emploi.collecte.alertes.hellowork import lire_hellowork
from assistant_emploi.collecte.alertes.lecteur import MessageAlerte, OffreVue
from assistant_emploi.collecte.vocabulaire import ChampsCollectes
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "hellowork"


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


def _lien(n: int) -> str:
    return (
        f"https://emails.hellowork.com/clic/fixture{n:02d}a/{3 * n}/fixture{n:02d}b/fixture{n:02d}c"
    )


def test_une_alerte_donne_toutes_ses_offres_avec_leur_lien_de_suivi():
    offres = lire_hellowork(_message("alerte.eml"))

    assert offres == [
        OffreVue(
            titre="Data Scientist H/F",
            entreprise="Lumen Analytics",
            lieu="Paris 15e - 75",
            lien_de_suivi=_lien(1),
            collectes=ChampsCollectes(contrat="cdi"),
            salaire="45 000 - 55 000 € / an",
        ),
        OffreVue(
            titre="Ingénieur Machine Learning H/F",
            entreprise="Vectorielle Santé",  # sans le badge « Super recruteur »
            lieu="Neuilly-sur-Seine - 92",
            lien_de_suivi=_lien(2),
            collectes=ChampsCollectes(contrat="cdd"),
        ),
        # Les Offres « publiées dernièrement » sous la sélection sont lues aussi.
        OffreVue(
            titre="Data Analyst Junior H/F",
            entreprise="Atelier Fictif",
            lieu="Lyon 3e - 69",
            lien_de_suivi=_lien(3),
            collectes=ChampsCollectes(contrat="cdi"),
        ),
    ]


def test_une_recommandation_sur_le_profil_se_lit_comme_une_alerte():
    offres = lire_hellowork(_message("recommandation.eml"))

    assert [(o.titre, o.entreprise, o.lieu, o.salaire, o.lien_de_suivi) for o in offres] == [
        ("Data Engineer H/F", "Brume Logistique", "Nantes - 44", "48 000 € / an", _lien(11)),
        ("Analytics Engineer H/F", "Lumen Analytics", "Île-de-France", None, _lien(12)),
    ]
    assert all(o.url is None for o in offres)  # l'URL vient de la résolution, pas du lecteur
