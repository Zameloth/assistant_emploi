"""Ce que les vérifications reçoivent : le texte généré et le contexte de l'Offre."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from assistant_emploi.collecte.vocabulaire import Contrat

Langue = Literal["fr", "en"]


class OffreVisee(BaseModel):
    entreprise: str
    intitule: str
    langue: Langue | None = None
    texte: str | None = None
    """Texte de l'Offre, pour en déduire la langue si `langue` n'est pas donnée."""
    contrat: Contrat | None = None


class Citation(BaseModel):
    """Un passage de Fiche projet cité par la rédaction."""

    fiche_id: str
    passage: str


class EntreeVerification(BaseModel):
    offre: OffreVisee
    lettre_tex: str
    """Contenu du `lettre_*.tex` écrit par l'agent (jamais le template)."""
    cv_tex: str
    """Contenu de la Variante CV `cv_*.tex` écrite par l'agent."""
    citations: list[Citation] = []
    fiches: dict[str, str] = {}
    """Texte des Fiches projet, par `fiche_id` (nom du fichier sans `.md`)."""
    termes_interdits: list[str] = []
    """La liste « pas d'expérience » du Dépôt emploi."""
    justifications: dict[str, str] = {}
    """Justification d'une surcharge de `accroche`, `valeur` ou `conclusion`, par macro."""
    depot: Path | None = None
    """Racine du Dépôt emploi (templates, contenus) ; requise pour compiler."""
