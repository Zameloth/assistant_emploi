"""L'adaptateur Langfuse du port `Notation` : le lot de scores POSTé à l'API publique."""

import json

import httpx
import pytest

from assistant_emploi.llm.notation_langfuse import NotationLangfuse, ScoresRefuses
from assistant_emploi.llm.ports import Score

TRACE = "0123456789abcdef0123456789abcdef"


def _notation(reponse: httpx.Response, requetes: list[httpx.Request]) -> NotationLangfuse:
    def servir(requete: httpx.Request) -> httpx.Response:
        requetes.append(requete)
        return reponse

    client = httpx.Client(base_url="https://langfuse.test", transport=httpx.MockTransport(servir))
    return NotationLangfuse(client)


def test_noter_envoie_un_score_numerique_a_identifiant_stable_par_trace():
    requetes: list[httpx.Request] = []

    _notation(httpx.Response(201, json={}), requetes).noter(
        [Score(TRACE, "distance_edition", 0.25), Score(TRACE, "tours_de_relecture", 2)]
    )

    [requete] = requetes
    assert (requete.method, requete.url.path) == ("POST", "/api/public/scores")
    assert json.loads(requete.content) == [
        {
            "id": f"{TRACE}:distance_edition",
            "name": "distance_edition",
            "traceId": TRACE,
            "dataType": "NUMERIC",
            "value": 0.25,
        },
        {
            "id": f"{TRACE}:tours_de_relecture",
            "name": "tours_de_relecture",
            "traceId": TRACE,
            "dataType": "NUMERIC",
            "value": 2.0,
        },
    ]


def test_un_lot_vide_n_appelle_pas_langfuse():
    requetes: list[httpx.Request] = []

    _notation(httpx.Response(201, json={}), requetes).noter([])

    assert requetes == []


def test_un_score_refuse_leve():
    reponse = httpx.Response(207, json={"rejected": 1, "errors": [{"message": "trace inconnue"}]})

    with pytest.raises(ScoresRefuses, match="trace inconnue"):
        _notation(reponse, []).noter([Score(TRACE, "distance_edition", 0.1)])
