"""Réglages des vérifications. Les valeurs que #8 et #14 ne fixent pas sont ici, à ajuster."""

from pathlib import Path

from pydantic import BaseModel, Field


class ConfigVerification(BaseModel):
    compiler: bool = True
    """Désactiver la compilation (contrôles `compilation` et `une_page` non évalués)."""
    chemins_tex: tuple[Path, ...] = ()
    """Dossiers ajoutés à TEXINPUTS (ex. `altacv.cls` quand TeX Live ne l'embarque pas)."""
    delai_compilation: float = 180.0

    # Non fixés par #8 ni #14.
    motivation_mots_min: int = Field(default=30, ge=0)
    motivation_mots_max: int = Field(default=150, ge=1)
    similarite_entreprise: float = Field(default=0.9, ge=0, le=1)
    similarite_poste: float = Field(default=0.8, ge=0, le=1)
