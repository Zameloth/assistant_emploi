"""L'adaptateur Langfuse du port `Notation` : `POST /api/public/scores` (version 4.91
auto-hébergée), en lot. Le format de l'API (`id`, `traceId`, `dataType`…) ne vit qu'ici et
dans la campagne de matching (#69), qui réutilise le client et l'envoi de ce module."""

from base64 import b64encode
from collections.abc import Sequence

import httpx

from assistant_emploi.config import Settings
from assistant_emploi.llm.ports import Score

DELAI_DE_NOTATION = 5.0
"""Secondes : une notation de relecture ne doit pas retenir longtemps ce qui l'envoie."""


class ScoresRefuses(Exception):
    """Langfuse a refusé une partie d'un lot de scores (réponse 207)."""


def client_langfuse(
    reglages: Settings, *, delai: float = 30, transport: httpx.BaseTransport | None = None
) -> httpx.Client | None:
    """Le client HTTP authentifié de l'instance Langfuse des réglages, ou `None` si elle n'est
    pas configurée."""
    if not (
        reglages.langfuse_host and reglages.langfuse_public_key and reglages.langfuse_secret_key
    ):
        return None
    identifiants = (
        f"{reglages.langfuse_public_key}:{reglages.langfuse_secret_key.get_secret_value()}"
    )
    jeton = b64encode(identifiants.encode()).decode()
    return httpx.Client(
        base_url=reglages.langfuse_host.rstrip("/"),
        headers={"Authorization": f"Basic {jeton}"},
        timeout=delai,
        transport=transport,
    )


def poster_les_scores(client: httpx.Client, scores: Sequence[dict]) -> None:
    """Envoie un lot de scores au format de l'API ; lève `ScoresRefuses` si Langfuse en refuse
    une partie, une erreur HTTP s'il refuse le lot."""
    if not scores:
        return
    reponse = client.post("/api/public/scores", json=list(scores))
    reponse.raise_for_status()
    if reponse.status_code == 207:
        corps = reponse.json()
        messages = "; ".join(e.get("message", "?") for e in corps.get("errors", []))
        raise ScoresRefuses(f"{corps.get('rejected', '?')} scores refusés : {messages}")


class NotationLangfuse:
    """Des scores numériques sur des traces, à l'identifiant stable `<trace>:<nom>` : renvoyé,
    un score remplace le précédent."""

    def __init__(self, client: httpx.Client):
        self._client = client

    @classmethod
    def depuis_reglages(
        cls, reglages: Settings, transport: httpx.BaseTransport | None = None
    ) -> "NotationLangfuse | None":
        """L'adaptateur de l'instance Langfuse des réglages, ou `None` sans Langfuse configuré."""
        client = client_langfuse(reglages, delai=DELAI_DE_NOTATION, transport=transport)
        return cls(client) if client else None

    def noter(self, scores: Sequence[Score]) -> None:
        poster_les_scores(
            self._client,
            [
                {
                    "id": f"{s.trace}:{s.nom}",
                    "name": s.nom,
                    "traceId": s.trace,
                    "dataType": "NUMERIC",
                    "value": float(s.valeur),
                }
                for s in scores
            ],
        )

    def fermer(self) -> None:
        self._client.close()
