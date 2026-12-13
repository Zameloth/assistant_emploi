"""Texte, langue, contrat, télétravail et ville d'une Offre d'ATS."""

import pytest

from assistant_emploi.collecte.ats.texte import (
    deduire_teletravail,
    extraire_ville,
    html_en_texte,
    lieu_hors_france,
    normaliser_contrat,
    teletravail_depuis_drapeaux,
    teletravail_depuis_libelle,
)
from assistant_emploi.texte import detecter_langue


@pytest.mark.parametrize(
    ("libelle", "attendu"),
    [
        ("CDI", "cdi"),
        ("Permanent", "cdi"),
        ("fulltime_permanent", "cdi"),
        ("CDD", "cdd"),
        ("Fixed-term", "cdd"),
        ("Short Term", "cdd"),
        ("Internship", "stage"),
        ("INTERN", "stage"),
        ("Stage de 6 mois", "stage"),
        ("Alternance", "alternance"),
        ("Contrat d'apprentissage", "alternance"),
        ("Contrat de professionnalisation", "contrat_pro"),
        ("CONTRACTOR", "freelance"),
        ("Freelance", "freelance"),
        ("Profession libérale", "freelance"),
        ("Intérim", "interim"),
        ("Volunteer", "autre"),
        ("International", "autre"),
        ("Internal Tools", "autre"),
        ("Contract", "autre"),
    ],
)
def test_le_contrat_prend_le_vocabulaire_du_critere_eliminatoire(libelle, attendu):
    assert normaliser_contrat(libelle) == attendu


@pytest.mark.parametrize(
    "libelle",
    ["Full-time", "FULL_TIME", "Part-time", "PartTime", "temps plein", "temps partiel", "", None],
)
def test_un_temps_de_travail_n_est_pas_un_contrat(libelle):
    assert normaliser_contrat(libelle) is None


def test_la_langue_ignore_l_article_a_et_lit_les_elisions_francaises():
    assert detecter_langue("We need a data engineer with a good eye for a clean design.") == "en"
    assert (
        detecter_langue("L'équipe d'ingénierie n'attend que vous : qu'est-ce qui vous retient ?")
        == "fr"
    )
    assert detecter_langue("MLOps") is None


def test_le_html_est_converti_en_texte_sans_script_ni_style():
    html = (
        "<style>.a{color:red}</style><p>Bonjour</p><script>alert('x')</script>"
        "<ul><li>Un</li><li>Deux</li></ul>"
    )

    assert html_en_texte(html) == "Bonjour\n\n- Un\n- Deux"


@pytest.mark.parametrize(
    ("kwargs", "attendu"),
    [
        ({"lieu": "Remote - France"}, "full_remote"),
        ({"intitule": "Data Engineer (Hybrid)"}, "hybride"),
        ({"texte": "Télétravail hybride : deux jours par semaine à distance."}, "hybride"),
        ({"texte": "This is a full remote position."}, "full_remote"),
        (
            {
                "lieu": "Paris",
                "texte": "Nous organisons des webinaires à distance et des séminaires.",
            },
            None,
        ),
        ({"texte": "Pas de remote possible pour ce poste."}, None),
        ({"texte": "Formation à distance de deux jours, puis poste au bureau."}, None),
        ({"lieu": "Paris", "intitule": "Stagiaire formation à distance"}, None),
    ],
)
def test_le_teletravail_se_deduit_du_lieu_de_l_intitule_ou_d_une_phrase_explicite(kwargs, attendu):
    assert deduire_teletravail(**kwargs) == attendu


def test_le_teletravail_se_lit_aussi_dans_un_libelle_ou_des_drapeaux():
    assert [
        teletravail_depuis_libelle(x) for x in ("Remote", "hybrid", "onsite", "OnSite", None, "x")
    ] == [
        "full_remote",
        "hybride",
        "sur_site",
        "sur_site",
        None,
        None,
    ]
    # Un drapeau `remote` ne dit pas « 100 % à distance » (il couvre le télétravail partiel) :
    # il n'existe pas ici, le modèle lit le texte.
    assert teletravail_depuis_drapeaux(hybrid=True) == "hybride"
    assert teletravail_depuis_drapeaux(hybrid=False, on_site=True) == "sur_site"
    assert teletravail_depuis_drapeaux(hybrid=False) is None


@pytest.mark.parametrize(
    ("lieu", "ville"),
    [
        ("Paris", "Paris"),
        ("Paris, France", "Paris"),
        ("Paris, Île-de-France, France", "Paris"),
        ("Paris, IDF, France", "Paris"),
        ("Paris, FR", "Paris"),
        ("Neuilly-sur-Seine - 92", "Neuilly-sur-Seine"),
        ("Paris 15e - 75", "Paris"),
        ("Lyon 1er - 69", "Lyon"),
        ("Ajaccio - 2A", "Ajaccio"),
        ("Paris, Île-de-France, France ; Lyon", None),
        ("Paris / Lyon", None),
        ("PARIS OFFICE or REMOTE FROM FRANCE", None),
        ("Remote - France", None),
        ("United States Remote", None),
        ("", None),
        # Les lieux d'Indeed : le département et l'arrondissement ne sont pas la ville.
        ("Paris (75)", "Paris"),
        ("Paris 4e (75)", "Paris"),
        ("Lyon 3e - 69", "Lyon"),
        ("Paris 15e - 75", "Paris"),
        ("Lyon 1er - 69", "Lyon"),
        ("Ajaccio - 2A", "Ajaccio"),
        ("Brières-les-Scellés (91)", "Brières-les-Scellés"),
        # Un arrondissement sans département (alertes Orange : « VILLE 2E ARRONDISSEMENT,PAYS »).
        ("PARIS 2E ARRONDISSEMENT,FRANCE", "PARIS"),
        ("Paris 15e", "Paris"),
        ("Lyon 1er, France", "Lyon"),
        ("Marseille 13", None),
        ("Paris 3eme", "Paris"),
        ("Paris 3è", "Paris"),
        ("Paris 16e arr.", "Paris"),
        ("Paris 16ème arr, France", "Paris"),
        ("Paris 2e arrondissement - 75", "Paris"),
        ("PARIS 2E ARRONDISSEMENT (75)", "PARIS"),
        ("Lyon 3eme arr. - 69", "Lyon"),
        # Le département ne fait pas d'un « remote », d'un pays ou d'une liste une ville.
        ("Télétravail (75)", None),
        ("Remote - 75", None),
        ("Hybrid (92)", None),
        ("France (75)", None),
        ("US - 100", None),
        ("Paris ou Lyon (69)", None),
        ("Paris office (75)", None),
        ("Hauts-de-Seine (92)", None),
        ("Île-de-France (75)", None),
        # Un chiffre qui n'est ni un département ni un arrondissement reste refusé.
        ("75008 Paris", None),
        ("2 rue de la Paix", None),
        ("Paris 75008", None),
        ("(75)", None),
        ("75", None),
        ("étranger, Belgique", None),  # le département 99 de France Travail
    ],
)
def test_la_ville_n_est_extraite_que_d_un_lieu_non_ambigu(lieu, ville):
    assert extraire_ville(lieu) == ville


def test_les_listes_html_de_lever_n_ont_ni_tiret_orphelin_ni_ligne_vide():
    html = "<div>\n\n<li>\n<p>Premier</p>\n</li>\n<li>\n<p>Second</p>\n</li>\n</div>"

    assert html_en_texte(html) == "- Premier\n- Second"


def test_les_contrats_normalises_par_les_ats_sont_ceux_des_criteres_eliminatoires():
    from typing import get_args

    from assistant_emploi.adequation import ChampsOffre
    from assistant_emploi.collecte.ats.texte import _CONTRATS
    from assistant_emploi.collecte.vocabulaire import Contrat

    for contrat, _ in _CONTRATS:
        assert contrat in get_args(Contrat)
        assert ChampsOffre(contrat=contrat).contrat == contrat
    assert normaliser_contrat("Unknown label") in get_args(Contrat)


@pytest.mark.parametrize(
    ("lieu", "hors_france"),
    [
        ("Paris, France", False),
        ("Lyon", False),
        ("Paris, FR", False),
        ("Remote - France", False),
        ("PARIS OFFICE or REMOTE FROM FR", False),
        ("Remote", False),  # ambigu : le Pré-tri tranchera
        ("EMEA", False),
        ("Europe", False),
        ("", False),
        ("London or Paris", False),  # un des lieux est en France
        ("Remote - US", True),  # le télétravail depuis l'étranger reste hors France
        ("United States Remote", True),
        ("London", True),
        ("London, United Kingdom", True),
        ("Berlin, DE", True),
        ("Austin, TX", True),
        ("New York ; San Francisco", True),
        ("Barcelona, Spain", True),
        ("étranger, Belgique", True),  # le département 99 de France Travail
        # Belgique, Luxembourg et « étranger » au milieu d'un lieu ne le sortent pas de France.
        ("Avenue de Luxembourg, Paris", False),
        ("Jardin du Luxembourg", False),
        ("Rue de Belgique, Lille", False),
        ("Quai de Belgique - 75", False),
        ("Paris - Luxembourg", False),
        ("Télétravail depuis l'étranger", False),
        ("Remote (étranger possible)", False),
    ],
)
def test_un_lieu_n_est_hors_de_france_que_sans_ambiguite(lieu, hors_france):
    assert lieu_hors_france(lieu) is hors_france
