"""Un PDF servi à la SPA (écran de Relecture, vue Envoi), sous son nom de fichier."""

import unicodedata
from urllib.parse import quote

from fastapi.responses import Response

REPONSE_PDF = {200: {"content": {"application/pdf": {}}}}
"""La réponse documentée d'une route qui sert un PDF (OpenAPI)."""


def reponse_pdf(contenu: bytes, nom: str) -> Response:
    """Le PDF affiché dans le navigateur, nommé `nom` : `filename*` en UTF-8 (RFC 6266), et
    `filename` en repli ASCII (accents retirés, guillemets écartés) pour les vieux clients."""
    ascii_ = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode()
    repli = ascii_.replace('"', "").replace("\\", "") or "document.pdf"
    return Response(
        contenu,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename=\"{repli}\"; filename*=UTF-8''{quote(nom)}",
            # Un brouillon se recompile sous la même URL (Tour de relecture, surcharge retirée).
            "Cache-Control": "no-store",
        },
    )
