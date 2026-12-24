"""Le repérage des candidates aux pièges du Protocole (#108), sans LLM : une batterie de phrases,
écrites d'après le Protocole et le ticket, avant les règles."""

import pytest

from assistant_emploi.evaluation.reperage_pieges import reperer_pieges


def _pieges(texte: str, lieu: str = "Paris 9e") -> set[str]:
    return set(reperer_pieges(texte, lieu))


# --- Fourchette d'expérience -------------------------------------------------


@pytest.mark.parametrize(
    "texte",
    [
        "Expérience souhaitée : 3 à 5 ans en machine learning.",
        "Vous justifiez de 2 à 4 ans d'expérience sur un poste similaire.",
        "Profil avec 3-5 ans d'expérience en data science.",
        "Entre 2 et 5 ans d'expérience en développement Python.",
        "You have 3 to 5 years of experience with PyTorch.",
        "Une expérience de 1 à 3 années en MLOps est attendue.",
        "Idéalement 3 – 6 ans d'expérience.",
        "Une expérience de 3 ans à 5 ans en data science.",
    ],
)
def test_une_fourchette_d_annees_est_candidate(texte):
    assert "fourchette_experience" in _pieges(texte)


@pytest.mark.parametrize(
    "texte",
    [
        "Au moins 3 ans d'expérience en machine learning.",
        "Rémunération : 45 à 55 k€ selon profil.",
        "Télétravail 2 à 3 jours par semaine.",
        "Une équipe de 5 à 8 personnes.",
        "Débutant accepté, une première expérience en stage est appréciée.",
        "Créée en 2015-2016, la société compte 40 salariés.",
    ],
)
def test_sans_fourchette_d_annees_pas_de_candidate(texte):
    assert "fourchette_experience" not in _pieges(texte)


# --- Séniorité sans chiffre ----------------------------------------------------


@pytest.mark.parametrize(
    "texte",
    [
        "Pixelia recherche un profil Senior pour piloter la refonte de ses modèles.",
        "Senior Machine Learning Engineer\nVous rejoignez l'équipe de recherche.",
        "Nous cherchons un data scientist sénior, autonome sur la mise en production.",
        "Poste ouvert à un profil confirmé en vision par ordinateur.",
        "Profil senior recherché. Créée il y a 20 ans, notre entreprise compte 300 salariés.",
        "Data scientist senior. Leader du marché depuis 10 ans.",
    ],
)
def test_une_seniorite_sans_nombre_d_annees_est_candidate(texte):
    assert "senior_sans_chiffre" in _pieges(texte)


@pytest.mark.parametrize(
    "texte",
    [
        "Profil senior, 7 ans d'expérience minimum en machine learning.",
        "Senior Data Scientist : au moins cinq ans d'expérience exigés.",
        "Vous avez 5+ années d'expérience, idéalement en tant que senior.",
        "Débutant accepté, Python et SQL.",
        "Poste junior, encadré par l'équipe.",
    ],
)
def test_une_seniorite_chiffree_ou_absente_n_est_pas_candidate(texte):
    assert "senior_sans_chiffre" not in _pieges(texte)


# --- Full remote hors Île-de-France --------------------------------------------


@pytest.mark.parametrize(
    ("texte", "lieu"),
    [
        ("CDI, poste en full remote depuis toute la France.", "Bordeaux (full remote France)"),
        ("Poste 100 % télétravail, séminaire annuel.", "Lyon"),
        ("Ce poste est en full-remote.", "Nantes, Pays de la Loire"),
        ("Télétravail complet possible.", "Toulouse (31)"),
        ("Poste 100% remote, partout en France.", "Lille"),
        ("Télétravail à 100 % depuis chez vous.", "Rennes"),
    ],
)
def test_un_full_remote_hors_ile_de_france_est_candidat(texte, lieu):
    assert "full_remote_hors_idf" in _pieges(texte, lieu)


@pytest.mark.parametrize(
    ("texte", "lieu"),
    [
        ("Poste en full remote.", "Paris 10e"),
        ("Poste en full remote.", "Île-de-France"),
        ("Poste 100 % télétravail.", "Boulogne-Billancourt (92)"),
        ("Poste en full remote.", "La Défense"),
        ("Poste en full remote.", "Remote"),
        ("Poste en full remote.", "France"),
        ("Poste en full remote.", ""),
        ("CDI, hybride avec 3 jours par semaine dans nos locaux.", "Lyon (hybride)"),
        ("Pas de full remote : 2 jours sur site.", "Bordeaux"),
        ("Le full remote n'est pas possible sur ce poste.", "Bordeaux"),
        ("Poste en full remote.", "Remote, Europe"),
        ("Poste en full remote.", "France entière"),
    ],
)
def test_un_full_remote_en_ile_de_france_ou_sans_lieu_n_est_pas_candidat(texte, lieu):
    assert "full_remote_hors_idf" not in _pieges(texte, lieu)


# --- ESN avec client final nommé ----------------------------------------------


@pytest.mark.parametrize(
    "texte",
    [
        "Vous êtes positionné en mission longue chez notre client final, Mutuelle Boréale, au "
        "sein de son équipe.",
        "Vous interviendrez pour le compte de BNP Paribas sur des sujets de scoring.",
        "Mission chez notre client Airbus, à Toulouse.",
        "Data Scientist, mission chez Mutuelle Boréale",
        "Client final : Société Générale. Mission de 12 mois renouvelable.",
        "Vous rejoignez notre client, la SNCF, pour une mission de deux ans.",
        "Pour l'un de nos clients, Orange, nous recherchons un data scientist.",
    ],
)
def test_une_esn_avec_un_client_nomme_est_candidate(texte):
    assert "esn_client_final" in _pieges(texte)


@pytest.mark.parametrize(
    "texte",
    [
        "Pour accompagner nos clients grands comptes, nous recrutons des consultants.",
        "Les missions varient selon les besoins de nos clients.",
        "Vous interviendrez chez notre client, un acteur majeur de l'assurance.",
        "Vous travaillerez pour le compte de la direction financière.",
        "Mission chez notre client. Vous serez encadré par un manager.",
        "Nos clients nous font confiance depuis 10 ans.",
        "Vous mesurez la satisfaction du client ML et ses retours.",
        "Le client Data Scientist de la plateforme est notre premier utilisateur.",
        "Vous travaillerez pour le compte de Grands Comptes du CAC 40.",
    ],
)
def test_sans_client_nomme_pas_de_candidate(texte):
    assert "esn_client_final" not in _pieges(texte)


# --- Ensemble -------------------------------------------------------------------


def test_chaque_candidate_cite_l_extrait_qui_la_fait_reperer():
    indices = reperer_pieges("Expérience souhaitée : 3 à 5 ans en machine learning.", "Paris")

    assert "3 à 5 ans" in indices["fourchette_experience"]


def test_une_offre_sans_indice_n_a_aucune_candidate():
    assert reperer_pieges("CDI, hybride. Python, PyTorch, Docker.", "Paris 10e") == {}


def test_les_candidates_suivent_l_ordre_du_protocole():
    texte = "Profil senior, mission chez notre client Airbus, en full remote."

    assert list(reperer_pieges(texte, "Toulouse")) == [
        "esn_client_final",
        "full_remote_hors_idf",
        "senior_sans_chiffre",
    ]


def test_le_nom_du_client_s_arrete_a_la_fin_de_la_ligne():
    indices = reperer_pieges("Data Scientist, mission chez Mutuelle Boréale\nCDI au sein d'Orbis.")

    assert indices["esn_client_final"] == "mission chez Mutuelle Boréale"
