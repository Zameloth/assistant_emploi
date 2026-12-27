"""Le lecteur des alertes Crédit Agricole (`groupecreditagricole@profils.org`), fonction pure.

La fixture est un `.eml` synthétique qui reprend la structure des emails réels : pour chaque Offre,
un bloc « titre (contrat) - référence », l'entité, le lieu et la description complète, puis le lien
« Consulter cette description de poste » vers `groupecreditagricole.jobs/fr/<slug>/<référence>/`.
"""

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.credit_agricole import lire_credit_agricole
from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte
from assistant_emploi.collecte.vocabulaire import ChampsCollectes
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "credit_agricole"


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


def test_une_alerte_donne_titre_contrat_entite_lieu_url_et_description_complete():
    premiere, seconde = lire_credit_agricole(_message("alerte.eml")).offres

    assert (premiere.titre, premiere.entreprise, premiere.lieu) == (
        "Data Scientist confirmé H/F",
        "Banque Fictive",  # l'entité est « société - direction » : la société seule
        "France",
    )
    assert premiere.collectes == ChampsCollectes(contrat="cdi")
    # Sans les paramètres du lien de l'email.
    assert premiere.url == "https://www.groupecreditagricole.jobs/fr/nos-offres-emploi/2026-900001/"
    assert (seconde.titre, seconde.entreprise, seconde.collectes) == (
        "Analyste Données H/F",
        "Assurances Fictives",
        ChampsCollectes(contrat="cdd"),
    )
    assert seconde.url == "https://www.groupecreditagricole.jobs/fr/nos-offres-emploi/2026-900002/"


def test_la_description_complete_est_gardee_comme_texte_de_l_offre():
    premiere, seconde = lire_credit_agricole(_message("alerte.eml")).offres

    assert premiere.texte == (
        "À propos de l'équipe Data\n"
        "Au sein de la Direction Data, vous concevez des modèles de scoring.\n"
        "Vos missions principales:\n"
        "Concevoir des modèles prédictifs\n"
        "Industrialiser les modèles en production\n"
        "Les raisons de nous rejoindre :\n"
        "Jusqu'à 2 jours de télétravail par semaine"
    )
    # Ni l'en-tête de l'autre Offre, ni l'invitation à consulter le lien.
    assert seconde.texte == (
        "Société du groupe, nous recherchons un analyste.\n"
        "Vos principales missions consisteront à :\n"
        "Contrôler la qualité des données"
    )


def test_une_entite_sans_direction_est_gardee_entiere():
    html = (_message("alerte.eml").corps_html or "").replace(
        "Assurances Fictives<br>", "Assurances Fictives-Groupe<br>"
    )

    _, seconde = lire_credit_agricole(replace(_message("alerte.eml"), corps_html=html)).offres

    assert seconde.entreprise == "Assurances Fictives-Groupe"


def test_un_bloc_sans_lieu_ne_prend_pas_la_description_pour_lieu():
    html = (_message("alerte.eml").corps_html or "").replace("France</span>", "</span>")

    premiere, seconde = lire_credit_agricole(
        replace(_message("alerte.eml"), corps_html=html)
    ).offres

    assert (premiere.entreprise, premiere.lieu) == ("Banque Fictive", "")
    assert premiere.texte is not None
    assert premiere.texte.startswith("À propos de l'équipe Data")
    assert seconde.texte is not None
    assert seconde.texte.startswith("Société du groupe")


def test_un_bloc_illisible_est_ignore_et_signale_sans_son_contenu(caplog):
    # La référence du bloc n'est plus celle de son lien.
    html = (_message("alerte.eml").corps_html or "").replace("- 2026-900002", "- 2026-999999")

    with caplog.at_level(logging.WARNING):
        lues = lire_credit_agricole(replace(_message("alerte.eml"), corps_html=html))

    assert [o.titre for o in lues.offres] == ["Data Scientist confirmé H/F"]
    assert lues.ignorees == 1
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
        "Alerte Crédit Agricole : 1 bloc ignoré (gabarit changé ?)"
    ]


def test_le_contenu_des_styles_et_des_scripts_n_est_pas_du_texte():
    html = (_message("alerte.eml").corps_html or "").replace(
        "Bonne réception,", "Bonne réception,<style>p { color: red }</style><script>x()</script>"
    )

    premiere, _ = lire_credit_agricole(replace(_message("alerte.eml"), corps_html=html)).offres

    assert premiere.titre == "Data Scientist confirmé H/F"


@pytest.mark.parametrize(
    "propriete", ["background-color", "border-color", "-webkit-text-fill-color"]
)
def test_seule_la_propriete_color_fait_d_un_span_un_en_tete(propriete):
    html = (_message("alerte.eml").corps_html or "").replace(
        "Contrôler la qualité des données",
        f'<span style="{propriete}: #595959">Contrôler la qualité des données</span>',
    )

    _, seconde = lire_credit_agricole(replace(_message("alerte.eml"), corps_html=html)).offres

    assert (seconde.entreprise, seconde.lieu) == ("Assurances Fictives", "France")
    assert seconde.texte is not None
    assert seconde.texte.endswith("Contrôler la qualité des données")


def test_un_email_sans_aucune_offre_leve_aucune_offre():
    message = replace(_message("alerte.eml"), corps_html="<p>Découvrez nos conseils.</p>")

    with pytest.raises(AucuneOffre):
        lire_credit_agricole(message)


def test_un_contrat_inconnu_ou_absent_reste_inconnu():
    html = _message("alerte.eml").corps_html or ""
    inconnu = html.replace("(CDI)", "(Statut particulier)").replace("(CDD)", "")

    premiere, seconde = lire_credit_agricole(
        replace(_message("alerte.eml"), corps_html=inconnu)
    ).offres

    assert premiere.collectes == ChampsCollectes()
    assert (seconde.titre, seconde.collectes) == ("Analyste Données H/F", ChampsCollectes())


def test_la_description_est_un_texte_partiel_tant_que_sa_completude_n_est_pas_demontree():
    offres = lire_credit_agricole(_message("alerte.eml")).offres

    assert offres and all(o.texte_partiel for o in offres)
