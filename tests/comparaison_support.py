"""L'agent de rédaction joué au port `SourceModeles`, pour les Comparaisons à l'aveugle (#71) et le
pré-filtre G-Eval (#72)."""

from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.llm import JournalCouts, SocleLLM


class Redacteur:
    """Joue l'agent de rédaction : écrit les deux brouillons par ses outils, les compile, rend sa
    sortie. Le texte écrit nomme le modèle, pour suivre chaque version."""

    def __init__(
        self,
        sans_motivation: str | None = None,
        panne_apres: int | None = None,
        compile_: bool = False,
        boucle: bool = False,
    ):
        self.sans_motivation = sans_motivation
        self.panne_apres = panne_apres
        self.boucle = boucle
        self.compile = compile_  # du vrai LaTeX : un seul test le paie
        self.runs = 0
        self.outils: set[str] = set()
        self.retours: list[ToolReturnPart] = []
        self.instructions: list[str] = []

    def fabrique(self, engine, reglages):
        return SocleLLM(_Source(self, reglages.llm_modele_redaction), JournalCouts(engine))

    def modele(self, nom: str):
        def repondre(messages, info):
            if self.boucle:
                return ModelResponse(parts=[ToolCallPart("ecrire_lettre", {"macros": {}})])
            if len(messages) == 1:
                self.runs += 1
                if self.panne_apres is not None and self.runs > self.panne_apres:
                    raise ModelAPIError(nom, "hébergeur en panne")
                self.outils = {o.name for o in info.function_tools}
                self.instructions.append(info.instructions)
                message = next(
                    p.content for p in messages[0].parts if isinstance(p, UserPromptPart)
                )
                macros = {"entreprise": "X", "poste": "Y"}
                if not (self.sans_motivation and self.sans_motivation in message):
                    macros["motivation"] = f"Motivation de {nom}."
                contenu = "eng_content" if "anglais" in message.split("\n")[0] else "fr_content"
                cv = {"contenu": contenu, "jobtitle": "ML", "cvaccroche": f"Accroche de {nom}."}
                return ModelResponse(
                    parts=[
                        ToolCallPart("ecrire_variante_cv", cv),
                        ToolCallPart("ecrire_lettre", {"macros": macros}),
                    ]
                )
            self.retours += [p for p in messages[-1].parts if isinstance(p, ToolReturnPart)]
            if self.compile and len(messages) == 3:
                return ModelResponse(parts=[ToolCallPart("compiler_brouillons", {})])
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {})])

        return FunctionModel(repondre, model_name=nom)


class _Source:
    def __init__(self, redacteur: Redacteur, nom: str):
        self.redacteur, self.nom = redacteur, nom

    def modele(self, etage, prompt):
        return self.redacteur.modele(self.nom)
