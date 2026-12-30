"""Rédiger pour une Offre sans Candidature, sans rien écrire dans le Dépôt emploi (#71) : les
brouillons restent en mémoire. L'agent est celui de la génération, avec les mêmes outils et les
mêmes refus ; seule la compilation passe par le service Dépôt, qui la fait dans une copie."""

import asyncio
from collections.abc import Mapping
from datetime import date

from assistant_emploi.depot import brouillons as fichiers_brouillons
from assistant_emploi.depot.compilation import ResultatCompilation
from assistant_emploi.depot.facade_mcp import creer_facade_de_redaction
from assistant_emploi.depot.fichiers import Brouillon, Brouillons, ContexteRedaction
from assistant_emploi.depot.port import Depot
from assistant_emploi.llm import Prompt, SocleLLM
from assistant_emploi.redaction.dossier import PremierJet
from assistant_emploi.redaction.generation import lancer_l_agent, premier_jet
from assistant_emploi.redaction.modeles import OffreVisee
from assistant_emploi.redaction.outils import toolset_de_la_facade
from assistant_emploi.texte import Langue


class BrouillonsEnMemoire:
    """Les brouillons d'une rédaction, tenus hors du Dépôt : le porteur des outils de l'agent."""

    def __init__(self, depot: Depot, contexte: ContexteRedaction):
        self._depot = depot
        self._contexte = contexte
        self._sources: dict[str, str] = {}

    def ecrire_variante_cv(
        self, dossier: str, *, langue: Langue, contenu: str, jobtitle: str, cvaccroche: str
    ) -> str:
        disponibles = {c.nom for c in self._contexte.contenus_cv}
        fichiers_brouillons.verifier_contenu(disponibles, contenu, langue)
        self._sources["cv"] = fichiers_brouillons.source_variante_cv(
            dossier, contenu, jobtitle, cvaccroche
        )
        return "cv.tex"

    def ecrire_lettre(self, dossier: str, *, macros: Mapping[str, str]) -> str:
        self._sources["lettre"] = fichiers_brouillons.source_lettre(
            dossier, macros, self._contexte.template_lettre.nom
        )
        return "lettre.tex"

    def compiler_brouillons(self, dossier: str) -> list[ResultatCompilation]:
        resultats = self._depot.compiler(
            self._sources.get("lettre", ""), self._sources.get("cv", "")
        )
        return [
            r
            if r.document in self._sources
            else ResultatCompilation(
                document=r.document, reussie=False, erreur="brouillon pas encore écrit"
            )
            for r in resultats
        ]

    def brouillons(self) -> Brouillons:
        return Brouillons(
            **{d: Brouillon(chemin=f"{d}.tex", tex=tex) for d, tex in self._sources.items()}
        )


async def rediger_hors_depot(
    socle: SocleLLM, prompt: Prompt, depot: Depot, offre: OffreVisee, jour: date
) -> PremierJet:
    """Le premier jet de cette version de l'assistant (prompt, et modèle du `socle`) pour
    l'Offre. La lettre passée pour la même entreprise n'est pas un exemple (leave-one-out)."""
    contexte = await asyncio.to_thread(depot.contexte_redaction_d_offre, offre.entreprise)
    porteur = BrouillonsEnMemoire(depot, contexte)
    await lancer_l_agent(
        socle,
        prompt,
        toolset_de_la_facade(creer_facade_de_redaction(porteur)),
        dossier="comparaison",
        offre=offre,
        contexte=contexte,
        jour=jour,
    )
    return premier_jet(porteur.brouillons())
