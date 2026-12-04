"""L'extraction d'une Offre depuis un texte, au seam `ExtracteurLLM.extraire`, sur cassettes.

`ENREGISTRER_CASSETTES=1` (avec `OPENROUTER_API_KEY`) enregistre les cassettes manquantes par de
vrais appels OpenRouter ; sans, une cassette manquante fait échouer le test.
"""

import asyncio
import os
from pathlib import Path

import pytest

from assistant_emploi.collecte.extraction import ExtracteurLLM, ExtractionEchouee
from assistant_emploi.config import Settings
from assistant_emploi.llm import SocleLLM

CASSETTES = Path(__file__).parent / "fixtures" / "llm" / "cassettes"

ANNONCE = """Brasserie Numérique — Ingénieur data (H/F)

Brasserie Numérique, éditeur de logiciels fictif basé à Lyon, recrute un Ingénieur data
en CDI. Poste en hybride : trois jours sur site, deux jours de télétravail par semaine.

Missions : construire et maintenir nos pipelines de données (Python, SQL, Airflow).
Profil : 2 ans d'expérience, goût pour la qualité de la donnée.
"""


@pytest.fixture
def extracteur(engine):
    mode = "enregistrement" if os.environ.get("ENREGISTRER_CASSETTES") == "1" else "cassette"
    reglages = Settings(_env_file=None, llm_mode=mode, llm_cassettes=CASSETTES)
    return ExtracteurLLM(SocleLLM.depuis_reglages(reglages, engine))


def test_un_texte_colle_donne_entreprise_intitule_ville_contrat_et_teletravail(extracteur):
    offre = asyncio.run(extracteur.extraire(ANNONCE))

    assert offre.entreprise == "Brasserie Numérique"
    assert offre.titre == "Ingénieur data"
    assert offre.ville == "Lyon"
    assert offre.contrat == "cdi"
    assert offre.teletravail == "hybride"
    assert "pipelines de données" in offre.texte


def test_un_texte_sans_offre_ne_donne_aucun_champ(extracteur):
    offre = asyncio.run(extracteur.extraire("Bonjour, voici ma liste de courses : pain, lait."))

    assert offre.entreprise is None
    assert offre.titre is None


def test_un_echec_du_modele_devient_une_extraction_echouee(engine):
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    class Casse:
        async def run(self, *_args, **_kwargs):
            raise UnexpectedModelBehavior("sortie invalide")

    class Socle:
        def agent(self, *_args, **_kwargs):
            return Casse()

    with pytest.raises(ExtractionEchouee):
        asyncio.run(ExtracteurLLM(Socle()).extraire(ANNONCE))
