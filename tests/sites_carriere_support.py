"""Transport factice des sites carrière : rejoue des réponses enregistrées par (méthode, URL),
jamais de réseau ; le robots.txt de chaque hôte est servi d'office."""

import json
from pathlib import Path

from assistant_emploi.collecte.ats import Reponse
from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnMemoire, ClientPoli

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sites_carriere"
ROBOTS_WORKDAY = (
    "User-agent: *\nDisallow: /Careers/\nDisallow: /equest/\nDisallow: /refreshFacet/\n"
)


def json_enregistre(nom: str) -> Reponse:
    texte = (FIXTURES / nom).read_text(encoding="utf-8")
    return Reponse(200, json.loads(texte), {"Content-Type": "application/json"}, texte)


class TransportEnregistre:
    def __init__(self, reponses: dict, robots: dict[str, str] | None = None) -> None:
        self._reponses = dict(reponses)
        self._robots = robots or {}
        self.requetes: list[tuple[str, str, object]] = []

    def envoyer(self, methode: str, url: str, *, corps: object = None) -> Reponse:
        self.requetes.append((methode, url, corps))
        if url.endswith("/robots.txt"):
            hote = url.split("/")[2]
            texte = self._robots.get(hote)
            if texte is None:
                return Reponse(404, None, {}, "")
            return Reponse(200, None, {"Content-Type": "text/plain"}, texte)
        cle = (
            (methode, url)
            if methode == "GET"
            else (methode, url, json.dumps(corps, sort_keys=True))
        )
        try:
            reponse = self._reponses[cle]
        except KeyError:
            raise LookupError(f"aucune réponse enregistrée pour {cle}") from None
        return reponse.pop(0) if isinstance(reponse, list) else reponse

    def appels(self, methode: str | None = None) -> list[str]:
        return [
            url
            for m, url, _ in self.requetes
            if not url.endswith("/robots.txt") and (methode is None or m == methode)
        ]


def corps(**valeurs) -> str:
    return json.dumps(valeurs, sort_keys=True)


def client_poli(transport, blocages=None) -> ClientPoli:
    return ClientPoli(
        transport,
        blocages if blocages is not None else BlocagesEnMemoire(),
        dormir=lambda _: None,
    )
