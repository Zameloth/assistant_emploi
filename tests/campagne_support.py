"""Ce que les tests de la campagne d'évaluation (#69) partagent : un « modèle » scripté qui
rejoue un scénario par Offre du golden set synthétique, enregistré en cassettes puis rejoué.

Le scénario est écrit à la main, Offre par Offre, avec ses Appréciations : les chiffres attendus
des tests se comptent sur ce tableau, pas avec le code testé. Aucun vrai appel LLM.
"""

import re
from typing import Any

from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant_emploi.llm import Etage
from assistant_emploi.llm.prompts import Prompt

COUT_PRE_TRI = 0.001
COUT_COMPLETE = 0.01

# Pré-tri : ce que le modèle « lit » dans le résumé, par (entreprise, intitulé) ; un champ absent
# prend la valeur par défaut. Le piège « 3 à 5 ans » est lu à tort comme 4 ans (fausse élimination).
_PRE_TRI_DEFAUT = {
    "contrat": "cdi",
    "teletravail": "hybride",
    "region": "Île-de-France",
    "experience_min_ans": None,
    "estimation": 70,
}
_PRE_TRI = {
    ("Lumen Analytics", "Stage Data Scientist (6 mois)"): {"contrat": "stage"},
    ("Nébuleuse Data", "Alternance Ingénieur ML"): {"contrat": "alternance"},
    ("Rhône IA", "Ingénieur IA"): {"region": "Auvergne-Rhône-Alpes"},
    ("Vectorielle Santé", "Ingénieur IA"): {"experience_min_ans": 4},
    ("Vectorielle Santé", "Data Scientist confirmé"): {"experience_min_ans": 5},
}

# Adéquation complète, par entreprise des Offres qui y arrivent : Appréciations de
# nature_technique, ambition, stack, seniorite, type_employeur, trajet, puis Verdict.
_C, _I, _X = "colle", "inconnu", "coince"
_COMPLETE = {
    "Lumen Analytics": ((_C, _C, _C, _C, _C, _C), "postuler", ["verbatim"]),
    "Nébuleuse Data": ((_C, _C, _C, _I, _C, _I), "postuler", []),
    "Marées Océanes": (
        (_C, _I, _C, _C, _C, _X),
        "postuler_sous_condition",
        ["verbatim", "Une phrase que l'Offre ne contient pas"],
    ),
    "Orbis Conseil": ((_I, _X, _C, _C, _X, _C), "passer", []),
    "Atelier Quantique": ((_C, _C, _C, _C, _C, _C), "postuler", ["verbatim"]),
    "Comptoir des Tableaux": ((_X, _X, _I, _C, _I, _C), "passer", []),
    "Pixelia": ((_C, _C, _C, _X, _C, _C), "postuler", []),
    "Régie Data Partenaires": ((_I, _I, _I, _I, _X, _I), "passer", []),
    "Ferrovia Logistique": ((_X, _X, _X, _C, _C, _C), "passer", []),
    "Orme Assurances": ((_C, _I, _C, _C, _C, _C), "passer", []),  # passer à 87,8 : incohérent
}
_CRITERES = ("nature_technique", "ambition", "stack", "seniorite", "type_employeur", "trajet")


def _ligne(contenu: str, nom: str) -> str:
    return re.search(rf"^{nom} : (.*)$", contenu, re.MULTILINE).group(1)  # type: ignore[union-attr]


def _critere(appreciation: str, citations: list[str]) -> dict[str, Any]:
    return {
        "appreciation": appreciation,
        "justification": f"Le critère {appreciation}.",
        "citations_offre": citations,
        "citations_fiches_projet": [],
    }


def _sortie_complete(entreprise: str, contenu: str) -> dict[str, Any]:
    appreciations, verdict, citations = _COMPLETE[entreprise]
    texte = contenu.split("## Texte de l'Offre\n\n", 1)[1]
    extrait = texte[:20]  # recopié mot pour mot
    citations = [extrait if c == "verbatim" else c for c in citations]
    criteres = {
        nom: _critere(appreciation, citations if nom == "stack" else [])
        for nom, appreciation in zip(_CRITERES, appreciations, strict=True)
    }
    return {
        "champs": {"contrat": "cdi", "teletravail": "hybride", "region": "Île-de-France"},
        **criteres,
        "verdict": verdict,
        "condition": "Vérifier le télétravail." if verdict == "postuler_sous_condition" else None,
        "synthese": f"Scénario écrit d'avance pour {entreprise}.",
    }


class ModelesScriptes:
    """Un `SourceModeles` (port du socle LLM) qui joue le scénario ci-dessus, avec un coût par
    appel comme OpenRouter le renvoie. Il sert d'enregistreur aux `Cassettes`."""

    def __init__(self) -> None:
        self.appels = 0
        self.contenus: list[str] = []

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        def repondre(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.appels += 1
            contenu = "\n".join(
                str(partie.content)
                for message in messages
                for partie in message.parts
                if isinstance(partie, UserPromptPart)
            )
            self.contenus.append(contenu)
            entreprise, intitule = _ligne(contenu, "Entreprise"), _ligne(contenu, "Intitulé")
            if prompt.nom == "pre_tri":
                sortie = {**_PRE_TRI_DEFAUT, **_PRE_TRI.get((entreprise, intitule), {})}
                cout = COUT_PRE_TRI
            else:
                sortie = _sortie_complete(entreprise, contenu)
                cout = COUT_COMPLETE
            return ModelResponse(
                parts=[ToolCallPart(info.output_tools[0].name, sortie)],
                model_name=f"scripte/{etage}",
                provider_details={"cost": cout},
            )

        return FunctionModel(repondre, model_name=f"scripte/{etage}")
