"""Authentification par l'identité Tailscale et protection CSRF (ADR 0003).

Middleware ASGI pur (et non `@app.middleware("http")`) : il voit aussi les scopes `websocket`,
qu'une future route WS ne doit pas pouvoir utiliser pour contourner l'authentification.
"""

import ipaddress
import logging

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from assistant_emploi.config import Settings

logger = logging.getLogger(__name__)

EN_TETE_IDENTITE = "Tailscale-User-Login"
IDENTITE_DEV = "dev"
# Seuls GET et HEAD échappent au contrôle cross-site : pas de CORS, tout est même origine.
METHODES_SURES = frozenset({"GET", "HEAD"})
# Liste fixe : healthcheck Docker et scrape Prometheus. Rien d'autre n'est exempté.
CHEMINS_EXEMPTES = frozenset({"/healthz", "/metrics"})
CODE_WS_REFUSE = 1008  # « policy violation »


def _origine_de_l_app(
    origine: str, scope: Scope, headers: Headers, origine_publique: str | None, *, attestee: bool
) -> bool:
    """`Origin` est-elle celle de l'app : `origine_publique` si elle est configurée (derrière
    `tailscale serve`, le schéma vu par uvicorn est faux), sinon `scheme://host`. Si le navigateur
    l'a `attestee` (`same-origin`), seul l'hôte est comparé : le schéma est déjà vérifié."""
    if origine_publique:
        return origine == origine_publique
    hote = headers.get("host")
    if attestee:
        return origine in (f"http://{hote}", f"https://{hote}")
    schema = {"ws": "http", "wss": "https"}.get(scope["scheme"], scope["scheme"])
    return origine == f"{schema}://{hote}"


def _origine_acceptee(
    scope: Scope,
    headers: Headers,
    origine_publique: str | None,
    origines_extension: frozenset[str],
) -> bool:
    """`Origin`, quand il est présent, est celui de l'app ou d'une extension configurée, et
    `Sec-Fetch-Site`, quand il est présent, le confirme. `same-origin` seul ne suffit pas : sous
    Firefox, toute extension qui a accès à l'app est vue ainsi (Chrome dit `none`). Sans aucun des
    deux en-têtes : refus."""
    site = headers.get("sec-fetch-site")
    origine = headers.get("origin")
    if origine in origines_extension:
        return site in (None, "same-origin", "none")
    if site not in (None, "same-origin"):
        return False
    if origine is None:
        return site is not None
    return _origine_de_l_app(
        origine, scope, headers, origine_publique, attestee=site == "same-origin"
    )


def _a_un_corps(headers: Headers) -> bool:
    if "transfer-encoding" in headers:
        return True
    longueur = headers.get("content-length", "0")
    return not longueur.isdigit() or int(longueur) > 0


def _est_json(headers: Headers) -> bool:
    return headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"


class MiddlewareSecurite:
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.dev = settings.auth_mode == "dev"
        self.login = settings.tailscale_login
        self.origine_publique = settings.public_origin
        self.origines_extension = frozenset(settings.origines_extension)
        self.sources = settings.sources_identite
        # Un réseau /0 (`SOURCES_IDENTITE=*`) : tout pair, même sans IP (client de test, socket).
        self.toute_source = any(reseau.prefixlen == 0 for reseau in self.sources)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):  # lifespan
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope["path"] in CHEMINS_EXEMPTES:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        refus = self._refus(scope, headers)
        if refus is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": CODE_WS_REFUSE})
        else:
            statut, detail = refus
            await JSONResponse({"detail": detail}, status_code=statut)(scope, receive, send)

    def _source_de_confiance(self, scope: Scope) -> bool:
        """L'IP du pair TCP (uvicorn tourne sans proxy-headers) doit être dans l'une des sources ;
        sans source, rien n'est cru (le démarrage est d'ailleurs refusé)."""
        if self.toute_source:
            return True
        client = scope.get("client")
        if not client:
            return False
        try:
            ip = ipaddress.ip_address(client[0])
        except ValueError:
            return False
        return any(ip in reseau for reseau in self.sources)

    def _refus(self, scope: Scope, headers: Headers) -> tuple[int, str] | None:
        if self.dev:
            scope.setdefault("state", {})["identite"] = IDENTITE_DEV
        else:
            identite = headers.get(EN_TETE_IDENTITE)
            if identite is not None and not self._source_de_confiance(scope):
                # Seule trace d'une forge depuis un container : l'IP et le chemin, jamais l'en-tête.
                client = scope.get("client")
                logger.warning(
                    "Identité refusée : source non fiable %s pour %s",
                    client[0] if client else "inconnue",
                    scope.get("path"),
                )
                return 403, "Accès refusé"
            if not self.login or identite != self.login:
                return 403, "Accès refusé"
            scope.setdefault("state", {})["identite"] = identite
        est_ws = scope["type"] == "websocket"
        if (est_ws or scope["method"] not in METHODES_SURES) and not _origine_acceptee(
            scope, headers, self.origine_publique, self.origines_extension
        ):
            return 403, "Requête cross-site refusée"
        if (
            not est_ws
            and scope["method"] not in METHODES_SURES
            and _a_un_corps(headers)
            and not _est_json(headers)
        ):
            return 415, "application/json requis"
        return None


def installer_securite(app: FastAPI, settings: Settings) -> None:
    # Vérifié ici et non dans le middleware, que Starlette ne construit qu'au premier appel.
    if settings.auth_mode == "demo":
        raise RuntimeError(
            "AUTH_MODE=demo n'est pas implémenté : démarrage refusé (échec fermé, ADR 0003)"
        )
    if settings.auth_mode == "tailscale" and not settings.sources_identite:
        raise RuntimeError(
            "SOURCES_IDENTITE est vide : démarrage refusé (échec fermé, ADR 0003). Sur aspire, "
            "compose.aspire.yml la fixe à la passerelle du réseau du Projet ; pour un essai local "
            "derrière `tailscale serve`, SOURCES_IDENTITE=* dans le .env (toute source)."
        )
    if settings.auth_mode == "dev":
        logger.warning("AUTH_MODE=dev : identité fixe, aucune authentification. Local seulement.")
    app.state.settings = settings
    app.add_middleware(MiddlewareSecurite, settings=settings)
