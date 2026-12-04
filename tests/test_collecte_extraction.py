"""L'extraction d'une Offre depuis un texte, au seam `ExtracteurLLM.extraire`.

Sur cassettes (`socle_sur_cassettes` : `ENREGISTRER_CASSETTES=1` les enregistre avec un vrai
modèle) ; les échecs, sur un modèle simulé.
"""

import asyncio

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.collecte.extraction import (
    ExtracteurLLM,
    ExtractionEchouee,
    ExtractionIndisponible,
)
from assistant_emploi.llm import JournalCouts, SocleLLM

TEXTE_OFFRE = """Brasserie Numérique — Ingénieur data (H/F)

Brasserie Numérique, éditeur de logiciels fictif basé à Lyon, recrute un Ingénieur data
en CDI. Poste en hybride : trois jours sur site, deux jours de télétravail par semaine.

Missions : construire et maintenir nos pipelines de données (Python, SQL, Airflow).
Profil : 2 ans d'expérience, goût pour la qualité de la donnée.
"""

TEXTE_AVEC_NAVIGATION = """Accueil | Rechercher une offre | Mon espace | Aide
Filtres : Lieu, Contrat, Salaire, Date de publication

Ingénieur data (H/F) - Lyon
Atelier Fictif recrute un Ingénieur data en CDI à Lyon, en télétravail partiel.
Missions : maintenir les pipelines de données (Python, SQL).
Profil : 2 ans d'expérience.

Mentions légales | Cookies | Plan du site | Contact
"""

TEXTE_OFFRE_SEUL = "\n".join(
    [
        "Atelier Fictif recrute un Ingénieur data en CDI à Lyon, en télétravail partiel.",
        "Missions : maintenir les pipelines de données (Python, SQL).",
        "Profil : 2 ans d'expérience.",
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
        "Coopérative Fictive du Verger - 44 - NANTES",
        "CDI - Temps plein",
        "Description du poste",
        "La Coopérative Fictive du Verger recherche",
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
TEXTE_PORTAIL = "\n".join([_NAVIGATION] * 4 + [CORPS_PORTAIL] + [_BAS_DE_PAGE] * 4)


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


def test_le_texte_de_l_offre_est_la_tranche_entre_les_reperes_du_modele(socle_sur_cassettes):
    offre = asyncio.run(ExtracteurLLM(socle_sur_cassettes).extraire(TEXTE_AVEC_NAVIGATION))

    assert offre.titre == "Ingénieur data"
    assert offre.texte == TEXTE_OFFRE_SEUL


def test_le_corps_d_une_offre_noye_dans_la_navigation_d_un_portail_est_delimite(
    socle_sur_cassettes,
):
    offre = asyncio.run(ExtracteurLLM(socle_sur_cassettes).extraire(TEXTE_PORTAIL))

    assert offre.titre == "Technicien de données"
    assert offre.ville == "Nantes"
    assert offre.texte is not None, "repli : les repères n'ont pas délimité le corps"
    assert "Vous automatisez les imports en Python et SQL." in offre.texte
    assert "Conseiller informatique" not in offre.texte
    assert "Mon espace personnel" not in offre.texte
    assert len(offre.texte) > 0.5 * len(CORPS_PORTAIL)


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
        sortie = {"debut_texte": "", "fin_texte": "", **champs}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

    return fonction


def test_les_reperes_tolerent_la_casse_et_les_espaces(engine):
    extracteur = _extracteur(
        engine,
        _repondre(
            entreprise="Atelier Fictif",
            titre="Ingénieur data",
            debut_texte="atelier   fictif RECRUTE un ingénieur data",
            fin_texte="Profil :  2 ans d'EXPÉRIENCE.",
        ),
    )

    offre = asyncio.run(extracteur.extraire(TEXTE_AVEC_NAVIGATION))

    assert offre.texte.startswith("Atelier Fictif recrute")
    assert offre.texte.endswith("Profil : 2 ans d'expérience.")
    assert "Mentions légales" not in offre.texte


def test_des_reperes_introuvables_laissent_le_texte_vide_et_sont_journalises(engine, caplog):
    extracteur = _extracteur(
        engine,
        _repondre(titre="Ingénieur data", debut_texte="mots inventés", fin_texte="par le modèle"),
    )

    offre = asyncio.run(extracteur.extraire(TEXTE_AVEC_NAVIGATION))

    assert offre.texte is None
    journal = " ".join(caplog.messages)
    assert "introuvables" in journal
    assert "mots inventés" not in journal and "par le modèle" not in journal


def test_des_reperes_vides_sont_journalises_sans_texte(engine, caplog):
    offre = asyncio.run(_extracteur(engine, _repondre(titre="Ingénieur data")).extraire("Menu"))

    assert offre.texte is None
    assert any("vides" in message for message in caplog.messages)


def test_des_reperes_inverses_laissent_le_texte_vide(engine):
    extracteur = _extracteur(
        engine,
        _repondre(
            titre="Ingénieur data",
            debut_texte="Profil : 2 ans d'expérience.",
            fin_texte="Atelier Fictif recrute",
        ),
    )

    assert asyncio.run(extracteur.extraire(TEXTE_AVEC_NAVIGATION)).texte is None


def test_une_tranche_trop_courte_pour_la_page_laisse_le_texte_vide(engine):
    page = TEXTE_AVEC_NAVIGATION + "Autres offres. " * 400
    extracteur = _extracteur(
        engine,
        _repondre(titre="Ingénieur data", debut_texte="Atelier Fictif recrute", fin_texte="en CDI"),
    )

    assert asyncio.run(extracteur.extraire(page)).texte is None


def test_une_sortie_sans_reperes_est_refusee(engine):
    def sans_reperes(messages, info):
        champs = {"entreprise": "Atelier Fictif", "titre": "Ingénieur data"}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, champs)])

    with pytest.raises(ExtractionEchouee):
        asyncio.run(_extracteur(engine, sans_reperes).extraire(TEXTE_OFFRE))


def _sequence(*sorties):
    """Une sortie par appel du modèle, dans l'ordre ; les appels sont comptés."""
    appels = []

    def fonction(messages, info):
        appels.append(messages)
        sortie = {"debut_texte": "", "fin_texte": "", **sorties[min(len(appels), len(sorties)) - 1]}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

    return fonction, appels


REPERES_OK = {"debut_texte": "Atelier Fictif recrute", "fin_texte": "2 ans d'expérience."}


def test_des_champs_remplis_sans_reperes_font_reessayer_le_modele_une_fois(engine):
    fonction, appels = _sequence(
        {"titre": "Ingénieur data"}, {"titre": "Ingénieur data", **REPERES_OK}
    )

    offre = asyncio.run(_extracteur(engine, fonction).extraire(TEXTE_AVEC_NAVIGATION))

    assert len(appels) == 2
    assert offre.texte.startswith("Atelier Fictif recrute")
    assert "repères" in str(appels[1][-1].parts[-1].content)


def test_un_second_echec_laisse_le_texte_vide_sans_erreur(engine):
    fonction, appels = _sequence({"titre": "Ingénieur data"})

    offre = asyncio.run(_extracteur(engine, fonction).extraire(TEXTE_AVEC_NAVIGATION))

    assert len(appels) == 2
    assert offre.titre == "Ingénieur data" and offre.texte is None


def test_sans_aucun_champ_rempli_le_modele_n_est_pas_relance(engine):
    fonction, appels = _sequence({})

    asyncio.run(_extracteur(engine, fonction).extraire("Bonjour"))

    assert len(appels) == 1
