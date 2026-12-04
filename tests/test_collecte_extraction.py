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


def test_le_texte_de_l_offre_extrait_est_sans_navigation(socle_sur_cassettes):
    offre = asyncio.run(ExtracteurLLM(socle_sur_cassettes).extraire(TEXTE_AVEC_NAVIGATION))

    assert offre.titre == "Ingénieur data"
    assert "pipelines de données" in offre.texte
    assert "Mentions légales" not in offre.texte
    assert "Filtres" not in offre.texte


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


def test_une_sortie_sans_texte_d_offre_est_refusee(engine):
    def sans_texte(messages, info):
        champs = {"entreprise": "Atelier Fictif", "titre": "Ingénieur data"}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, champs)])

    with pytest.raises(ExtractionEchouee):
        asyncio.run(_extracteur(engine, sans_texte).extraire(TEXTE_OFFRE))
