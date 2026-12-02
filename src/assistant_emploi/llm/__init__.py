"""Socle LLM commun aux agents PydanticAI : étages de modèles, coûts, traces et cassettes.

Usage type :

    socle = SocleLLM.depuis_reglages(ReglagesLLM(), engine)
    agent = socle.agent(Prompt.charger(chemin), etage=Etage.TRIAGE, output_type=PreTri,
                        variables={"attentes": attentes})
    resultat = await agent.run(texte_de_l_offre)

Le seam de substitution est le port `SourceModeles` : `OpenRouter` en production, `Cassettes`
en CI et en démo, un faux en test.
"""

from assistant_emploi.llm.cassettes import CassetteManquante, Cassettes
from assistant_emploi.llm.couts import JournalCouts, TotalJournalier
from assistant_emploi.llm.openrouter import OpenRouter
from assistant_emploi.llm.ports import Etage, SourceModeles
from assistant_emploi.llm.prompts import Prompt
from assistant_emploi.llm.reglages import ReglagesLLM
from assistant_emploi.llm.socle import SocleLLM
from assistant_emploi.llm.traces import configurer_traces

__all__ = [
    "CassetteManquante",
    "Cassettes",
    "Etage",
    "JournalCouts",
    "OpenRouter",
    "Prompt",
    "ReglagesLLM",
    "SocleLLM",
    "SourceModeles",
    "TotalJournalier",
    "configurer_traces",
]
