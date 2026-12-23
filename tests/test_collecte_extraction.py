"""L'extraction d'une Offre depuis un texte, au seam `ExtracteurLLM.extraire`.

Sur cassettes (`socle_sur_cassettes` : `ENREGISTRER_CASSETTES=1` les enregistre avec un vrai
modèle) ; les échecs, sur un modèle simulé.
"""

import asyncio

import pytest
from balises_support import entre_balises
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.collecte.extraction import (
    ExtracteurLLM,
    ExtractionEchouee,
    ExtractionIndisponible,
    IndicesPage,
)
from assistant_emploi.collecte.page import lire_page
from assistant_emploi.llm import JournalCouts, SocleLLM

TEXTE_OFFRE = """Brasserie Numérique — Ingénieur data (H/F)

Brasserie Numérique, éditeur de logiciels fictif basé à Lyon, recrute un Ingénieur data
en CDI. Poste en hybride : trois jours sur site, deux jours de télétravail par semaine.

Missions : construire et maintenir nos pipelines de données (Python, SQL, Airflow).
Profil : 2 ans d'expérience, goût pour la qualité de la donnée.
"""

TEXTE_AVEC_NAVIGATION = """Accueil | Rechercher une Offre | Mon espace | Aide
Filtres : Lieu, Contrat, Salaire, Date de publication

Ingénieur data (H/F) - Lyon
Atelier Fictif recrute un Ingénieur data en CDI à Lyon, en télétravail partiel.
Missions : maintenir les pipelines de données (Python, SQL) et former les équipes.
Profil : 2 ans d'expérience, rigueur et goût du travail en équipe.
Conditions : 35 heures, rémunération selon profil.

Mentions légales | Cookies | Plan du site | Contact
"""
# Les lignes non vides : 1 navigation, 2 filtres, 3 à 7 l'Offre, 8 mentions légales.
TEXTE_OFFRE_SEUL = "\n".join(
    [
        "Ingénieur data (H/F) - Lyon",
        "Atelier Fictif recrute un Ingénieur data en CDI à Lyon, en télétravail partiel.",
        "Missions : maintenir les pipelines de données (Python, SQL) et former les équipes.",
        "Profil : 2 ans d'expérience, rigueur et goût du travail en équipe.",
        "Conditions : 35 heures, rémunération selon profil.",
    ]
)

_NAVIGATION = "\n".join(
    [
        "Portail public de l'emploi",
        "Accueil",
        "Rechercher une offre",
        "Mes candidatures",
        "Mon espace personnel",
        "Aide et contact",
        "Se connecter",
        "S'inscrire",
        "Retour aux résultats",
        "Partager cette offre",
        "Imprimer",
        "Signaler",
    ]
)
_BAS_DE_PAGE = "\n".join(
    [
        "Offres similaires",
        "Conseiller informatique - Brest",
        "Chargé de projet - Nantes",
        "Plan du portail",
        "Accessibilité : partiellement conforme",
        "Mentions légales",
        "Gestion des cookies",
        "Données personnelles",
        "Conditions générales d'utilisation",
        "Nos partenaires",
        "Suivez-nous",
    ]
)
CORPS_PORTAIL = "\n".join(
    [
        "Technicien de données (H/F)",
        "44 - NANTES",
        "Description du poste",
        "Une coopérative recherche",
        "un technicien de données pour son site de Nantes.",
        "Vous fiabilisez les tableaux de bord des producteurs.",
        "Vous automatisez les imports en Python et SQL.",
        "Vous formez les équipes aux nouveaux outils.",
        "Profil recherché",
        "Une première expérience en analyse de données.",
        "Rigueur et goût du travail en équipe.",
        "Conditions : 35 heures, télétravail partiel possible.",
    ]
)
BLOC_EMPLOYEUR = "\n".join(
    [
        "Entreprise",
        "Coopérative Fictive du Verger",
        "Coopérative agricole de 120 salariés.",
    ]
)
LIGNE_CONTRAT = "\n".join(["Caractéristiques", "Contrat à durée indéterminée", "Temps plein"])
CARTES_AUTRES_OFFRES = [
    ("Conseiller informatique (H/F)", "29 - BREST", "Atelier Vélo Fictif"),
    ("Chargé de projet (H/F)", "35 - RENNES", "Maison Fictive du Cidre"),
    ("Analyste financier (H/F)", "31 - TOULOUSE", "Mutuelle Fictive du Sud"),
]


def _divs(texte: str) -> str:
    return "".join(f"<div>{ligne}</div>" for ligne in texte.splitlines())


PORTAIL_HTML = (
    "<html><head><title>Technicien de données - Portail public de l'emploi</title>"
    '<meta name="description" content="Offre de technicien de données à Nantes"></head><body>'
    + _divs(_NAVIGATION)
    + "".join(
        f"<article><h2>{titre}</h2><p>{lieu}</p><p>{entreprise}</p><p>CDD</p></article>"
        for titre, lieu, entreprise in CARTES_AUTRES_OFFRES * 3
    )
    + "<h1>Technicien de données (H/F)</h1>"
    + _divs("\n".join(CORPS_PORTAIL.splitlines()[1:]))
    + _divs(LIGNE_CONTRAT)
    + _divs(BLOC_EMPLOYEUR)
    + _divs(_BAS_DE_PAGE)
    + "</body></html>"
)
# Les cartes d'autres Offres précèdent le h1 : la page est ancrée dessus, elles n'atteignent pas
# le modèle.
PAGE_PORTAIL = lire_page(PORTAIL_HTML)
LIGNES_PORTAIL = PAGE_PORTAIL.texte.splitlines()
TRANCHE_PORTAIL = "\n".join(
    LIGNES_PORTAIL[: LIGNES_PORTAIL.index("Coopérative agricole de 120 salariés.") + 1]
)


class SourceEnPanne:
    """Un `SourceModeles` dont le modèle répond mal ou ne répond pas."""

    def __init__(self, comportement):
        self._comportement = comportement

    def modele(self, etage, prompt):
        return FunctionModel(self._comportement, model_name="modele-simule")


def _extracteur(engine, comportement) -> ExtracteurLLM:
    return ExtracteurLLM(SocleLLM(SourceEnPanne(comportement), JournalCouts(engine)))


def test_un_texte_colle_donne_entreprise_intitule_ville_contrat_et_teletravail(
    socle_sur_cassettes,
):
    offre = asyncio.run(ExtracteurLLM(socle_sur_cassettes).extraire(TEXTE_OFFRE))

    assert offre.entreprise == "Brasserie Numérique"
    assert offre.titre == "Ingénieur data"
    assert offre.ville == "Lyon"
    assert offre.contrat == "cdi"
    assert offre.teletravail == "hybride"
    assert "pipelines de données" in offre.texte


def test_le_texte_de_l_offre_est_la_tranche_des_lignes_choisies_par_le_modele(
    socle_sur_cassettes,
):
    offre = asyncio.run(ExtracteurLLM(socle_sur_cassettes).extraire(TEXTE_AVEC_NAVIGATION))

    assert offre.titre == "Ingénieur data"
    assert offre.texte == TEXTE_OFFRE_SEUL


def test_la_page_d_un_portail_donne_l_offre_du_h1_et_non_une_carte_d_autres_offres(
    socle_sur_cassettes,
):
    assert "Conseiller informatique (H/F)" not in PAGE_PORTAIL.texte
    assert PAGE_PORTAIL.indices.h1 == "Technicien de données (H/F)"

    offre = asyncio.run(
        ExtracteurLLM(socle_sur_cassettes).extraire(PAGE_PORTAIL.texte, PAGE_PORTAIL.indices)
    )

    assert offre.titre == "Technicien de données"
    assert offre.ville == "Nantes"
    assert offre.entreprise == "Coopérative Fictive du Verger"
    assert offre.contrat == "cdi"
    assert offre.texte == TRANCHE_PORTAIL, "repli ou tranche différente : les lignes sont fausses"


def test_un_texte_sans_offre_ne_donne_aucun_champ(socle_sur_cassettes):
    offre = asyncio.run(
        ExtracteurLLM(socle_sur_cassettes).extraire("Bonjour, voici ma liste : pain, lait.")
    )

    assert offre.entreprise is None
    assert offre.titre is None


def test_une_sortie_inutilisable_est_une_extraction_echouee(engine):
    def pas_de_sortie_typee(messages, info):
        return ModelResponse(parts=[TextPart("je ne sais pas")])

    with pytest.raises(ExtractionEchouee):
        asyncio.run(_extracteur(engine, pas_de_sortie_typee).extraire(TEXTE_OFFRE))


def test_un_fournisseur_en_erreur_rend_l_extraction_indisponible(engine):
    def en_panne(messages, info):
        raise ModelHTTPError(503, "modele-simule")

    with pytest.raises(ExtractionIndisponible):
        asyncio.run(_extracteur(engine, en_panne).extraire(TEXTE_OFFRE))


def test_un_fournisseur_injoignable_rend_l_extraction_indisponible(engine):
    from pydantic_ai.exceptions import ModelAPIError

    def injoignable(messages, info):
        raise ModelAPIError("modele-simule", "connexion refusée")

    with pytest.raises(ExtractionIndisponible):
        asyncio.run(_extracteur(engine, injoignable).extraire(TEXTE_OFFRE))


def _repondre(**champs):
    def fonction(messages, info):
        sortie = {"ligne_debut": 0, "ligne_fin": 0, **champs}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

    return fonction


def test_le_modele_recoit_le_texte_en_lignes_non_vides_numerotees(engine):
    vu = []

    def fonction(messages, info):
        vu.append(str(messages[0].parts[-1].content))
        return _repondre()(messages, info)

    asyncio.run(_extracteur(engine, fonction).extraire("Accueil\n\n  Menu  \nOffre"))

    assert vu == ["<page>\n[1] Accueil\n[2] Menu\n[3] Offre\n</page>"]


def test_le_texte_est_les_lignes_de_debut_a_fin_du_texte_non_numerote(engine):
    extracteur = _extracteur(engine, _repondre(titre="Ingénieur data", ligne_debut=3, ligne_fin=7))

    offre = asyncio.run(extracteur.extraire(TEXTE_AVEC_NAVIGATION))

    assert offre.texte == TEXTE_OFFRE_SEUL


@pytest.mark.parametrize(
    ("debut", "fin", "raison"),
    [(3, 99, "hors plage"), (0, 7, "hors plage"), (7, 3, "inversées"), (3, 4, "trop courte")],
)
def test_des_bornes_inutilisables_laissent_le_texte_vide_et_sont_journalisees(
    engine, caplog, debut, fin, raison
):
    extracteur = _extracteur(
        engine, _repondre(titre="Ingénieur data", ligne_debut=debut, ligne_fin=fin)
    )

    offre = asyncio.run(extracteur.extraire(TEXTE_AVEC_NAVIGATION))

    assert offre.texte is None
    journal = " ".join(caplog.messages)
    assert raison in journal
    assert "Atelier Fictif" not in journal  # les mots de l'Offre ne vont pas au journal


def test_sans_offre_les_bornes_sont_nulles_et_rien_n_est_journalise_comme_erreur(engine):
    offre = asyncio.run(_extracteur(engine, _repondre()).extraire("Menu"))

    assert offre.texte is None


def test_une_sortie_sans_bornes_est_refusee(engine):
    def sans_bornes(messages, info):
        champs = {"entreprise": "Atelier Fictif", "titre": "Ingénieur data"}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, champs)])

    with pytest.raises(ExtractionEchouee):
        asyncio.run(_extracteur(engine, sans_bornes).extraire(TEXTE_OFFRE))


def _sequence(*sorties):
    """Une sortie par appel du modèle, dans l'ordre ; les appels sont comptés."""
    appels = []

    def fonction(messages, info):
        appels.append(messages)
        sortie = {"ligne_debut": 0, "ligne_fin": 0, **sorties[min(len(appels), len(sorties)) - 1]}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

    return fonction, appels


BONNES_LIGNES = {"ligne_debut": 3, "ligne_fin": 7}


def test_des_champs_remplis_sans_lignes_font_reessayer_le_modele_une_fois(engine):
    fonction, appels = _sequence(
        {"titre": "Ingénieur data"}, {"titre": "Ingénieur data", **BONNES_LIGNES}
    )

    offre = asyncio.run(_extracteur(engine, fonction).extraire(TEXTE_AVEC_NAVIGATION))

    assert len(appels) == 2
    assert offre.texte == TEXTE_OFFRE_SEUL
    assert "ligne" in str(appels[1][-1].parts[-1].content)


def test_un_second_echec_laisse_le_texte_vide_sans_erreur(engine):
    fonction, appels = _sequence({"titre": "Ingénieur data"})

    offre = asyncio.run(_extracteur(engine, fonction).extraire(TEXTE_AVEC_NAVIGATION))

    assert len(appels) == 2
    assert offre.titre == "Ingénieur data" and offre.texte is None


def test_sans_aucun_champ_rempli_le_modele_n_est_pas_relance(engine):
    fonction, appels = _sequence({})

    asyncio.run(_extracteur(engine, fonction).extraire("Bonjour"))

    assert len(appels) == 1


INDICES = IndicesPage(
    titre_page="Ingénieur data - Atelier Fictif | Portail",
    h1="Ingénieur data (H/F) - Lyon",
    description="Atelier Fictif recrute",
)


def test_les_indices_de_la_page_precedent_le_texte_numerote_hors_numerotation(engine):
    vu = []

    def fonction(messages, info):
        vu.append(str(messages[0].parts[-1].content))
        return _repondre()(messages, info)

    asyncio.run(_extracteur(engine, fonction).extraire("Accueil\nOffre", INDICES))

    assert vu[0].startswith("Indices de la page")
    [indices] = entre_balises(vu[0], "indices")
    assert "Titre principal (h1) : Ingénieur data (H/F) - Lyon" in indices
    assert entre_balises(vu[0], "page") == ["[1] Accueil\n[2] Offre"]
    assert vu[0].index("Description : Atelier Fictif recrute") < vu[0].index("[1] Accueil")


def test_un_titre_sans_rapport_avec_le_h1_fait_reessayer_puis_est_accepte_corrige(engine):
    fonction, appels = _sequence(
        {"titre": "Conseiller informatique", **BONNES_LIGNES},
        {"titre": "INGENIEUR Data", **BONNES_LIGNES},
    )

    offre = asyncio.run(_extracteur(engine, fonction).extraire(TEXTE_AVEC_NAVIGATION, INDICES))

    assert len(appels) == 2
    assert offre.titre == "INGENIEUR Data"
    assert "Ingénieur data (H/F) - Lyon" in str(appels[1][-1].parts[-1].content)


def test_un_titre_sans_rapport_apres_le_reessai_fait_echouer_l_extraction(engine):
    fonction, appels = _sequence({"titre": "Conseiller informatique", **BONNES_LIGNES})

    with pytest.raises(ExtractionEchouee):
        asyncio.run(_extracteur(engine, fonction).extraire(TEXTE_AVEC_NAVIGATION, INDICES))

    assert len(appels) == 2


def test_sans_h1_le_titre_n_est_pas_controle(engine):
    fonction, appels = _sequence({"titre": "Conseiller informatique", **BONNES_LIGNES})
    indices = IndicesPage(titre_page="Portail de l'emploi")

    offre = asyncio.run(_extracteur(engine, fonction).extraire(TEXTE_AVEC_NAVIGATION, indices))

    assert len(appels) == 1 and offre.titre == "Conseiller informatique"
