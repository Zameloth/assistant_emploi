"""Le lecteur des alertes France Travail, fonction pure : un email stocké donne ses Offres vues.

Les fixtures sont des `.eml` synthétiques qui reprennent la structure HTML des emails réels : une
carte par Offre (lien `candidat.francetravail.fr/offres/recherche/detail/<id>` portant le titre et
le lieu « <département> - <ville> » précédé de « <entreprise> - » quand France Travail la connaît,
puis le contrat, le salaire, l'extrait de description et « Offre n°<id> »). L'email ne donne pas de
date de publication.
"""

import re
from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.francetravail import lire_francetravail
from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "francetravail"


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


def _offre(identifiant: int) -> str:
    return f"https://candidat.francetravail.fr/offres/recherche/detail/{identifiant}"


def test_une_alerte_donne_l_url_sans_suivi_le_titre_l_entreprise_et_le_lieu_de_chaque_offre():
    offres = lire_francetravail(_message("trois_offres.eml")).offres

    assert [(o.url, o.titre, o.entreprise, o.lieu) for o in offres] == [
        (_offre(8100001), "Data Scientist H/F", "Lumen Analytics", "Paris 15e - 75"),
        (_offre(8100002), "Ingénieur(e) Machine Learning (H/F)", "", "Neuilly-sur-Seine - 92"),
        (
            _offre(8100003),
            "Consultant Data - Mission freelance",
            "Atelier Fictif & Associés",
            "Paris - 75",
        ),
    ]


def test_le_contrat_le_salaire_et_l_extrait_sont_lus_sans_date():
    offres = lire_francetravail(_message("trois_offres.eml")).offres

    assert [(o.collectes.contrat, o.salaire_affiche) for o in offres] == [
        ("cdi", None),  # « Non renseigné » : inconnu
        ("cdd", "Mensuel de 3500 Euros à 4200 Euros sur 12 mois"),
        ("freelance", None),  # « Profession libérale »
    ]
    assert offres[0].texte is not None
    assert offres[0].texte.startswith("Contexte\nNous recherchons un(e) Data Scientist")
    assert offres[0].texte.endswith("outils de test...")
    assert {o.publiee_le for o in offres} == {None}


def test_une_alerte_de_dix_offres_les_donne_toutes_et_seulement_elles():
    offres = lire_francetravail(_message("dix_offres.eml")).offres

    assert [o.url for o in offres] == [_offre(8200000 + n) for n in range(1, 11)]
    assert [o.titre for o in offres][:2] == ["Analyste données n°1 H/F", "Analyste données n°2 H/F"]
    assert [o.lieu for o in offres] == [
        "Paris - 75",
        "Nanterre - 92",
        "Paris 9e - 75",
        "Saint-Maur-des-Fossés - 94",
        "Versailles - 78",
        "Saint-Denis - 93",
        "Paris - 75",
        "Boulogne-Billancourt - 92",
        "Île-de-France",  # une région seule : pas de ville
        "Lyon 3e - 69",
    ]


def test_un_email_sans_aucune_carte_leve_aucune_offre():
    message = replace(_message("trois_offres.eml"), corps_html="<html><body>Bonjour</body></html>")

    with pytest.raises(AucuneOffre):
        lire_francetravail(message)


def test_un_lien_sans_id_se_replie_sur_le_numero_d_offre_du_texte():
    html = _message("trois_offres.eml").corps_html or ""
    message = replace(
        _message("trois_offres.eml"),
        corps_html=html.replace("/detail/8100002?", "/detail/?"),
    )

    offres = lire_francetravail(message).offres

    assert [o.url for o in offres] == [_offre(8100001), _offre(8100002), _offre(8100003)]


def test_le_contrat_et_le_salaire_se_reperent_a_leur_icone_pas_a_leur_ordre():
    html = _message("trois_offres.eml").corps_html or ""
    # Plus d'icône de contrat sur la 2e carte : sa ligne de salaire ne devient pas son contrat.
    sans_icone = html.replace("icon-sm-edit.png", "icon-sm-autre.png", 2)
    message = replace(_message("trois_offres.eml"), corps_html=sans_icone)

    offres = lire_francetravail(message).offres

    assert [o.collectes.contrat for o in offres] == [None, None, "freelance"]
    assert offres[1].salaire_affiche == "Mensuel de 3500 Euros à 4200 Euros sur 12 mois"


def test_le_departement_99_est_un_lieu_a_l_etranger():
    html = _message("dix_offres.eml").corps_html or ""
    message = replace(
        _message("dix_offres.eml"),
        corps_html=html.replace("69 - Lyon 3e Arrondissement", "99 - Belgique"),
    )

    *_, derniere = lire_francetravail(message).offres

    assert derniere.lieu == "étranger, Belgique"  # hors France, et le pays n'est pas une ville


def test_le_suffixe_pays_de_l_entreprise_est_retire():
    offres = lire_francetravail(_message("dix_offres.eml")).offres

    assert [o.entreprise for o in offres if o.entreprise] == ["Société Imaginaire"]


def test_une_ligne_sans_icone_ne_reprend_pas_l_icone_de_la_ligne_precedente():
    html = _message("trois_offres.eml").corps_html or ""
    # La 2e carte perd l'icône de son salaire : sa ligne ne doit pas écraser son contrat (« edit »).
    sans_icone = re.sub(r'<img src="[^"]*icon-sm-clock\.png"[^>]*>', "", html)
    message = replace(_message("trois_offres.eml"), corps_html=sans_icone)

    offres = lire_francetravail(message).offres

    assert [o.collectes.contrat for o in offres] == ["cdi", "cdd", "freelance"]
    assert [o.salaire_affiche for o in offres] == [None, None, None]


def test_le_numero_d_offre_du_pied_de_page_n_est_pas_celui_de_la_derniere_carte():
    html = _message("trois_offres.eml").corps_html or ""
    message = replace(
        _message("trois_offres.eml"),
        corps_html=(
            html.replace("/detail/8100003?", "/detail/?").replace(
                "</body>", "Offre n°9999999</body>"
            )
        ),
    )

    offres = lire_francetravail(message).offres

    assert offres[2].url == _offre(8100003)


def test_l_extrait_d_une_alerte_est_un_texte_partiel():
    offres = lire_francetravail(_message("trois_offres.eml")).offres

    assert all(o.texte_partiel for o in offres)


def test_une_carte_sans_extrait_n_a_ni_texte_ni_texte_partiel():
    html = re.sub(
        r"Contexte\nNous recherchons un\(e\) Data Scientist[^<]*",
        "",
        _message("trois_offres.eml").corps_html or "",
    )

    premiere, *autres = lire_francetravail(
        replace(_message("trois_offres.eml"), corps_html=html)
    ).offres

    assert (premiere.texte, premiere.texte_partiel) == (None, False)
    assert all(o.texte_partiel for o in autres)
