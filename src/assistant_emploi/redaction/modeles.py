"""Ce que les vérifications reçoivent : le texte généré et le contexte de l'Offre."""

from pydantic import BaseModel

from assistant_emploi.collecte.vocabulaire import Contrat
from assistant_emploi.depot.compilation import ResultatCompilation
from assistant_emploi.depot.fichiers import FicheProjet, TemplateLettre
from assistant_emploi.llm.balises import baliser_offre
from assistant_emploi.redaction.rapport import DecisionSurProposition, Document
from assistant_emploi.texte import Langue


class OffreVisee(BaseModel):
    entreprise: str
    intitule: str
    ville: str | None = None
    langue: Langue | None = None
    texte: str | None = None
    """Texte de l'Offre, pour en déduire la langue si `langue` n'est pas donnée."""
    contrat: Contrat | None = None


class Citation(BaseModel):
    """Un passage de Fiche projet cité par la rédaction."""

    fiche_id: str
    passage: str


class TexteLibre(BaseModel):
    """Un texte libre écrit par l'agent (lettre longue, réponse de formulaire)."""

    nom: str
    texte: str


class EntreeVerification(BaseModel):
    offre: OffreVisee
    lettre_tex: str
    """Contenu du `lettre_*.tex` écrit par l'agent (jamais le template)."""
    cv_tex: str
    """Contenu de la Variante CV `cv_*.tex` écrite par l'agent."""
    textes_libres: list[TexteLibre] = []
    citations: list[Citation] = []
    fiches: list[FicheProjet] = []
    termes_interdits: list[str] = []
    """La liste « pas d'expérience » du Dépôt emploi ; vide, la vérification n'est pas évaluée."""
    justifications: dict[str, str] = {}
    """Justification d'une surcharge de `accroche`, `valeur` ou `conclusion`, par macro."""
    decisions_surcharges: dict[str, DecisionSurProposition] = {}
    """Les décisions de l'utilisateur en Relecture sur les surcharges, par macro : une surcharge
    acceptée vaut justification."""
    compilations: list[ResultatCompilation] | None = None
    """Résultats de `Depot.compiler` ; absents, la compilation n'est pas évaluée."""
    template_lettre: TemplateLettre | None = None
    """Le template chargé par la lettre ; absent, ce qu'il lit n'est pas évalué."""

    def sources(self) -> dict[Document, str]:
        """Les deux sources LaTeX écrites par l'agent, par document."""
        return {"lettre": self.lettre_tex, "cv": self.cv_tex}


def offre_balisee(offre: OffreVisee, si_texte_absent: str) -> str:
    """L'Offre telle que la lit un agent de rédaction : un contenu tiers, entre ses balises
    (#121)."""
    return baliser_offre(
        f"Intitulé : {offre.intitule}\n"
        f"Entreprise : {offre.entreprise or 'inconnue'}\n"
        f"Lieu : {offre.ville or 'inconnu'}\n\n"
        f"## Texte de l'Offre\n\n{offre.texte or si_texte_absent}"
    )
