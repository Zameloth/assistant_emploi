"""Réglages des vérifications. Les valeurs que #8 et #14 ne fixent pas sont ici, à ajuster."""

from pydantic import BaseModel, Field


class ConfigVerification(BaseModel):
    motivation_mots_min: int = Field(default=60, ge=0)
    motivation_mots_max: int = Field(default=240, ge=1)
    """Fourchette de `\\motivation` : les 13 lettres validées font de 69 à 220 mots."""
    similarite_poste: float = Field(default=0.8, ge=0, le=1)
    """Coefficient de Dice minimal entre `\\poste` et l'intitulé de l'Offre."""
