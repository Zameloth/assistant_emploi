"""Le lecteur des alertes HelloWork, fonction pure : un email stocké donne ses Offres vues, avec le
lien de suivi de chacune (résolu ensuite par `LiensDeSuivi`, jamais par le lecteur).

Les fixtures sont des `.eml` synthétiques qui reprennent la structure HTML des emails réels
(cartes `bg-dark-cards`, étiquettes `bg-dark-tags` : lieu, contrat, salaire s'il est affiché) ;
`alerte@` (alertes) et `notification@` (recommandations sur le profil) ont le même gabarit.
"""

import base64
from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.hellowork import lire_hellowork
from assistant_emploi.collecte.alertes.lecteur import MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.lecture import AucuneOffre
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


def _lien_non_decodable(n: int) -> str:
    """Un lien de suivi dont le dernier segment ne se décode pas (format changé) : il passera par
    `LiensDeSuivi`."""
    return (
        f"https://emails.hellowork.com/clic/fixture{n:02d}a/{3 * n}/fixture{n:02d}b/fixture{n:02d}c"
    )


def _offre(identifiant: int) -> str:
    return f"https://www.hellowork.com/fr-fr/emplois/{identifiant}.html"


def test_une_alerte_donne_toutes_ses_offres_avec_l_url_decodee_du_lien_de_suivi():
    offres = lire_hellowork(_message("alerte.eml"))

    assert offres == [
        OffreVue(
            titre="Data Scientist H/F",
            entreprise="Lumen Analytics",
            lieu="Paris 15e - 75",
            url=_offre(7100001),  # sans ses paramètres utm
            collectes=ChampsCollectes(contrat="cdi"),
            salaire_affiche="45 000 - 55 000 € / an",
        ),
        OffreVue(
            titre="Ingénieur Machine Learning H/F",
            entreprise="Vectorielle Santé",  # sans le badge « Super recruteur »
            # Un lien qui ne se décode pas est laissé à la résolution par le réseau.
            lieu="Neuilly-sur-Seine - 92",
            lien_de_suivi=_lien_non_decodable(2),
            collectes=ChampsCollectes(contrat="cdd"),
        ),
        # Les Offres « publiées dernièrement » sous la sélection sont lues aussi.
        OffreVue(
            titre="Data Analyst Junior H/F",
            entreprise="Atelier Fictif",
            lieu="Lyon 3e - 69",
            lien_de_suivi=_lien_non_decodable(3),
            collectes=ChampsCollectes(contrat="cdi"),
        ),
    ]


def test_l_adresse_du_destinataire_codee_dans_le_lien_n_est_jamais_gardee():
    offres = lire_hellowork(_message("alerte.eml"))

    assert "camille.martin" not in repr(offres)


def test_une_recommandation_sur_le_profil_se_lit_comme_une_alerte():
    offres = lire_hellowork(_message("recommandation.eml"))

    assert [(o.titre, o.entreprise, o.lieu, o.salaire_affiche, o.url) for o in offres] == [
        ("Data Engineer H/F", "Brume Logistique", "Nantes - 44", "48 000 € / an", _offre(7100011)),
        ("Analytics Engineer H/F", "Lumen Analytics", "Île-de-France", None, _offre(7100012)),
    ]
    assert all(o.lien_de_suivi is None for o in offres)


def test_un_email_sans_aucune_carte_leve_aucune_offre():
    # Un gabarit changé : le lecteur ne reconnaît plus aucune carte.
    message = replace(_message("alerte.eml"), corps_html="<p>Découvrez nos conseils.</p>")

    with pytest.raises(AucuneOffre):
        lire_hellowork(message)


def _carte_unique(lien: str) -> MessageAlerte:
    """Un email HelloWork d'une seule carte, dont le titre mène à `lien`."""
    html = (
        '<table><tr><td class="bg-dark-cards"><table>'
        f'<tr><td><a class="dark-style-color font-mob-16" href="{lien}">Data Engineer H/F</a>'
        "</td></tr>"
        '<tr><td><table><tr><td class="dark-style-color">Lumen Analytics</td></tr></table>'
        "</td></tr>"
        '<tr><td><a class="bg-dark-tags" href="#">Paris - 75</a>'
        '<a class="bg-dark-tags" href="#">CDI</a></td></tr>'
        "</table></td></tr></table>"
    )
    return replace(_message("alerte.eml"), corps_html=html)


def _lien_code(texte: str) -> str:
    charge = base64.urlsafe_b64encode(texte.encode()).decode().rstrip("=")
    return f"https://emails.hellowork.com/clic/u/1/s/{charge}"


ADRESSE = "camille.martin@example.com"
SEPARATEUR = "\U0001faa2"


@pytest.mark.parametrize(
    "lien",
    [
        "https://[emails.hellowork.com/clic/u/1/s/abc",  # crochet mal fermé dans le lien
        _lien_code(f"{ADRESSE}{SEPARATEUR}https://[www.hellowork.com/fr-fr/emplois/123.html"),
        # Un netloc qui, normalisé NFKC, contiendrait un `#` : l'erreur citerait le netloc.
        _lien_code(f"{ADRESSE}{SEPARATEUR}https://www.hellowork.com＃{ADRESSE}/x"),
    ],
)
def test_un_lien_forge_qui_ne_se_decode_pas_passe_par_le_repli_sans_lever(lien):
    (offre,) = lire_hellowork(_carte_unique(lien))

    assert (offre.url, offre.lien_de_suivi) == (None, lien)


@pytest.mark.parametrize(
    "texte",
    [
        f"{ADRESSE}{SEPARATEUR}https://www.hellowork.com/fr-fr/emplois/123.html?email={ADRESSE}",
        f"{ADRESSE}{SEPARATEUR}https://camille.martin@www.hellowork.com/fr-fr/emplois/123.html",
        # L'ordre inverse, avec un paramètre qui n'est pas de suivi : l'adresse le prolonge.
        f"https://www.hellowork.com/fr-fr/emplois/123.html?ref=x{SEPARATEUR}{ADRESSE}",
    ],
)
def test_l_url_decodee_est_reconstruite_de_l_id_seul(texte):
    (offre,) = lire_hellowork(_carte_unique(_lien_code(texte)))

    assert offre.url == "https://www.hellowork.com/fr-fr/emplois/123.html"
    assert "camille" not in repr(offre.url)
