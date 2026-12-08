"""Où le navigateur supervisé voit les PDF du Dossier.

`Candidatures/` du clone du Dépôt emploi est monté en lecture seule, au même chemin, dans neko
et dans pilote (`DOM.setFileInputFiles` ouvre le fichier côté Chromium). Ce chemin est dans le
home de l'utilisateur neko, où s'ouvre le sélecteur de fichiers de Chromium ; compose.yml monte
le volume sur la même valeur.
"""

from pathlib import PurePosixPath

CANDIDATURES_DANS_LE_NAVIGATEUR = "/home/neko/Candidatures"
"""Le chemin de `Candidatures/` dans neko et dans pilote."""

_DOSSIER_DU_DEPOT = "Candidatures"


def chemin_dans_le_navigateur(relatif: str) -> str:
    """Traduit un chemin relatif au Dépôt (`Candidatures/<dossier>/<fichier>.pdf`) en chemin
    vu par le navigateur. Lève `ValueError` hors de `Candidatures/` (jamais le Profil ni les
    Fiches projet) ou pour un chemin absolu ou qui remonte (`..`)."""
    chemin = PurePosixPath(relatif)
    if chemin.is_absolute() or ".." in chemin.parts or chemin.parts[:1] != (_DOSSIER_DU_DEPOT,):
        raise ValueError(f"pas un fichier de {_DOSSIER_DU_DEPOT}/ : {relatif!r}")
    if len(chemin.parts) < 2:
        raise ValueError(f"pas un fichier de {_DOSSIER_DU_DEPOT}/ : {relatif!r}")
    return str(PurePosixPath(CANDIDATURES_DANS_LE_NAVIGATEUR, *chemin.parts[1:]))
