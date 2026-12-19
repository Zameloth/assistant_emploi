"""L'API de recherche du site carrière de Capgemini (`cg-jobstream-api`, non documentée).

`GET https://cg-jobstream-api.azurewebsites.net/api/job-search?country_code=fr-fr[&search=…]&page=N`
(N à partir de 1, 15 Offres par page) donne `total` et `data`, les plus récemment mises à jour
d'abord, avec la description complète : aucun détail n'est à demander. L'URL de
`entreprises_cibles.yaml` porte le pays et la recherche ; le polling y ajoute `page`.

La clé ATS est `capgemini:<pays>:<ref>` (`ref`, « 606796-fr_FR », est stable). `updated_at` change
chaque nuit pour toutes les Offres : la publication est `indexed_at`, la première indexation.
"""

from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from assistant_emploi.collecte.ats.adaptateurs import lire_date
from assistant_emploi.collecte.ats.port import OffreAts
from assistant_emploi.collecte.ats.texte import (
    deduire_teletravail,
    html_en_texte,
    normaliser_contrat,
)
from assistant_emploi.collecte.sites_carriere.politesse import ClientPoli, ErreurSite
from assistant_emploi.collecte.sites_carriere.port import Board, Connues, Liste, OffreListee
from assistant_emploi.collecte.url import construire_cle_ats
from assistant_emploi.texte import detecter_langue

PAGES_MAX = 5
"""Le plafond de pages lues par polling (75 Offres) : affiner `search` dans l'URL au besoin."""


class Capgemini:
    format = "capgemini"
    nom = "capgemini"

    def __init__(self, client: ClientPoli, *, pages_max: int = PAGES_MAX) -> None:
        self._client = client
        self._pages_max = pages_max

    def board(self, url: str) -> Board:
        return Board(ats=self.nom, slug=_pays(url))

    def lister(self, url: str, *, entreprise: str, connues: Connues) -> Liste:
        pays = _pays(url)
        offres: list[OffreListee] = []
        for page in range(1, self._pages_max + 1):
            reponse = self._client.get(_avec_page(url, page))
            if reponse.statut != 200 or not isinstance(reponse.corps, dict):
                raise ErreurSite(f"Capgemini : statut {reponse.statut} ou réponse illisible")
            donnees = reponse.corps.get("data") or []
            de_la_page = [
                OffreListee(cle_ats=o.cle_ats, offre=o)
                for o in (self._offre(pays, brute, entreprise) for brute in donnees)
            ]
            offres += de_la_page
            if not donnees or len(offres) >= int(reponse.corps.get("total") or 0):
                return Liste(offres, complete=True)
            cles = [o.cle_ats for o in de_la_page]
            if set(cles) <= connues(cles):
                return Liste(offres, complete=False)
        return Liste(offres, complete=False)

    def detailler(self, listee: OffreListee, *, entreprise: str) -> OffreAts | None:
        return listee.offre  # la liste donne déjà tout

    def _offre(self, pays: str, brute: dict, entreprise: str) -> OffreAts:
        try:
            ref, titre = brute["ref"], brute["title"]
        except KeyError as manque:
            raise ErreurSite(f"Capgemini : Offre sans {manque}") from None
        lieu = (brute.get("location") or "").strip()
        texte = html_en_texte(brute.get("description") or "") or (
            brute.get("description_stripped") or ""
        )
        publication = lire_date(brute.get("indexed_at"))
        return OffreAts(
            cle_ats=construire_cle_ats(self.nom, pays, ref),
            intitule=titre,
            entreprise=entreprise,
            lieu=lieu,
            contrat=normaliser_contrat(brute.get("contract_type")),
            teletravail=deduire_teletravail(lieu=lieu, intitule=titre),
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=brute.get("apply_job_url") or "",
            publiee_le=publication,
            premiere_publication_le=publication,
        )


def _pays(url: str) -> str:
    pays = parse_qs(urlsplit(url).query).get("country_code")
    if not pays:
        raise ValueError(f"URL Capgemini sans country_code : {url}")
    return pays[0].lower()


def _avec_page(url: str, page: int) -> str:
    parties = urlsplit(url)
    requete = [(k, v) for k, v in parse_qs(parties.query).items() if k != "page"]
    plate = [(k, v) for k, valeurs in requete for v in valeurs] + [("page", str(page))]
    return urlunsplit(parties._replace(query=urlencode(plate)))
