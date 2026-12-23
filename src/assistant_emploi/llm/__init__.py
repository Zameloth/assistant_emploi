"""Socle LLM commun aux agents PydanticAI : étages de modèles, coûts, traces et cassettes.

Usage type :

    reglages = Settings()
    socle = SocleLLM.depuis_reglages(
        reglages, engine, pseudonymes=pseudonymes_des_reglages(reglages)
    )  # redaction.donnees_personnelles : le fournisseur ne voit que des jetons
    agent = socle.agent(Prompt.charger(chemin), etage=Etage.TRIAGE, output_type=PreTri,
                        variables={"attentes": attentes})   # préfixe mis en cache
    resultat = await agent.run(texte_de_l_offre)            # contenu variable

Le seam de substitution est le port `SourceModeles` : `OpenRouter` en production, `Cassettes`
en CI et en démo, un faux en test. L'export des traces se règle une fois par processus, avec
`traces_du_processus` (déjà branché dans le lifespan web et au lancement du worker).
"""

from assistant_emploi.llm.cassettes import CassetteEffortDifferent, CassetteManquante, Cassettes
from assistant_emploi.llm.couts import JournalCouts, TotalJournalier
from assistant_emploi.llm.openrouter import OpenRouter
from assistant_emploi.llm.ports import Etage, SourceModeles
from assistant_emploi.llm.prompts import Prompt
from assistant_emploi.llm.socle import SocleLLM
from assistant_emploi.llm.traces import configurer_traces, traces_du_processus

__all__ = [
    "CassetteEffortDifferent",
    "CassetteManquante",
    "Cassettes",
    "Etage",
    "JournalCouts",
    "OpenRouter",
    "Prompt",
    "SocleLLM",
    "SourceModeles",
    "TotalJournalier",
    "configurer_traces",
    "traces_du_processus",
]
