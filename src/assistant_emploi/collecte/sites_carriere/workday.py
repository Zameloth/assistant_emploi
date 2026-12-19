"""Workday CXS : l'API JSON qu'appelle le front de tout site `*.myworkdayjobs.com` (non documentée).

- Liste : `POST https://<hôte>/wday/cxs/<tenant>/<site>/jobs`, corps
  `{"appliedFacets": {...}, "limit": 20, "offset": n, "searchText": "..."}`, les plus récentes
  d'abord. L'URL de `entreprises_cibles.yaml` porte le filtre dans sa requête : `searchText` est la
  recherche, tout autre paramètre une facette (`locationCountry=<id>`, répétable ; les identifiants
  se lisent dans les `facets` de la réponse). Workday ne donne le `total` qu'en première page
  (0 ensuite) : la liste est finie quand ce total est atteint, ou à la première page courte.
- Détail : `GET https://<hôte>/wday/cxs/<tenant>/<site><externalPath>`, pour une Offre nouvelle
  seulement. Il sert aussi l'enrichissement par lien (`recuperer_lien`) de toute Offre dont l'URL
  mène à `*.myworkdayjobs.com`, Entreprise cible ou non.

La clé ATS est celle que `analyser_url` tire de l'URL publique (`workday:<tenant>:<id>`, l'ID étant
la fin du dernier segment après son premier `_`) : l'Offre listée et l'Offre vue par un lien se
rejoignent. Le tenant est le premier label de l'hôte, comme dans l'URL publique.
"""

from urllib.parse import parse_qs, urlsplit

from assistant_emploi.collecte.ats.adaptateurs import lire_date
from assistant_emploi.collecte.ats.client import Reponse
from assistant_emploi.collecte.ats.port import OffreAts
from assistant_emploi.collecte.ats.texte import (
    deduire_teletravail,
    html_en_texte,
    teletravail_depuis_libelle,
)
from assistant_emploi.collecte.sites_carriere.politesse import ClientPoli, ErreurSite
from assistant_emploi.collecte.sites_carriere.port import Board, Connues, Liste, OffreListee
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.texte import detecter_langue

TAILLE_PAGE = 20
"""Le `limit` qu'utilise le front Workday (au-delà, l'API refuse)."""
PAGES_MAX = 5
"""Le plafond de pages lues par polling : 100 Offres, une dizaine de minutes au pire avec les
détails. Une recherche trop large n'est jamais lue en entier : affiner `searchText` et les
facettes de l'URL."""


class _Endpoint:
    """Les morceaux d'une URL CXS (`/wday/cxs/<tenant>/<site>/...`)."""

    def __init__(self, hote: str, tenant: str, site: str) -> None:
        self.hote, self.tenant, self.site = hote, tenant, site

    @property
    def base(self) -> str:
        return f"https://{self.hote}/wday/cxs/{self.tenant}/{self.site}"

    @property
    def slug(self) -> str:
        return self.hote.split(".", 1)[0]

    def url_publique(self, chemin_offre: str) -> str:
        return f"https://{self.hote}/{self.site}{chemin_offre}"


def _endpoint_de_config(url: str) -> _Endpoint:
    parties = urlsplit(url)
    morceaux = parties.path.strip("/").split("/")
    if len(morceaux) < 4 or morceaux[:2] != ["wday", "cxs"]:
        raise ValueError(f"URL Workday CXS attendue (/wday/cxs/<tenant>/<site>/jobs) : {url}")
    return _Endpoint((parties.hostname or "").lower(), morceaux[2], morceaux[3])


class WorkdayCxs:
    format = "workday_cxs"
    nom = "workday"

    def __init__(
        self, client: ClientPoli, *, taille_page: int = TAILLE_PAGE, pages_max: int = PAGES_MAX
    ) -> None:
        self._client = client
        self._taille_page = taille_page
        self._pages_max = pages_max

    def board(self, url: str) -> Board:
        return Board(ats=self.nom, slug=_endpoint_de_config(url).slug)

    def lister(self, url: str, *, entreprise: str, connues: Connues) -> Liste:
        endpoint = _endpoint_de_config(url)
        requete = parse_qs(urlsplit(url).query)
        recherche = " ".join(requete.pop("searchText", []))
        facettes = {nom: [v for valeur in valeurs for v in valeur.split(",") if v]
                    for nom, valeurs in requete.items()}  # fmt: skip
        offres: list[OffreListee] = []
        total: int | None = None
        for page in range(self._pages_max):
            reponse = self._lire(
                self._client.post_json(
                    f"{endpoint.base}/jobs",
                    {
                        "appliedFacets": facettes,
                        "limit": self._taille_page,
                        "offset": page * self._taille_page,
                        "searchText": recherche,
                    },
                ),
                endpoint.hote,
            )
            if reponse is None:
                raise ErreurSite(f"Workday : liste introuvable (404) chez {endpoint.hote}")
            postes = reponse.corps.get("jobPostings") or []
            de_la_page = [self._listee(endpoint, p) for p in postes]
            offres += de_la_page
            if total is None:
                total = int(reponse.corps.get("total") or 0)
            if len(postes) < self._taille_page or len(offres) >= total:
                return Liste(offres, complete=True)
            cles = [o.cle_ats for o in de_la_page]
            if set(cles) <= connues(cles):
                return Liste(offres, complete=False)
        return Liste(offres, complete=False)

    def detailler(self, listee: OffreListee, *, entreprise: str) -> OffreAts | None:
        assert listee.detail is not None
        return self._detail(listee.detail, entreprise)

    def recuperer_lien(self, url: str, *, entreprise: str | None = None) -> OffreAts | None:
        """L'Offre d'une URL publique `https://<tenant>.wdN.myworkdayjobs.com/[<langue>/]<site>/
        job/...`, par son endpoint CXS ; `None` si l'URL n'en est pas une ou si l'Offre n'est plus
        publiée. La page HTML elle-même n'est jamais demandée."""
        parties = urlsplit(url)
        hote = (parties.hostname or "").lower()
        morceaux = [m for m in parties.path.split("/") if m]
        if not hote.endswith(".myworkdayjobs.com") or "job" not in morceaux:
            return None
        indice = morceaux.index("job")
        if indice == 0:
            return None
        if morceaux[-1] == "apply":
            morceaux = morceaux[:-1]
        endpoint = _Endpoint(hote, hote.split(".", 1)[0], morceaux[indice - 1])
        chemin = "/" + "/".join(morceaux[indice:])
        return self._detail(f"{endpoint.base}{chemin}", entreprise or endpoint.slug)

    def _listee(self, endpoint: _Endpoint, poste: dict) -> OffreListee:
        chemin = poste["externalPath"]
        reference = analyser_url(endpoint.url_publique(chemin))
        if reference is None or reference.cle_ats is None:
            raise ErreurSite(f"Workday : chemin d'Offre illisible {chemin!r}")
        return OffreListee(cle_ats=reference.cle_ats, detail=f"{endpoint.base}{chemin}")

    def _detail(self, url_detail: str, entreprise: str) -> OffreAts | None:
        parties = urlsplit(url_detail)
        hote = (parties.hostname or "").lower()
        reponse = self._lire(self._client.get(url_detail), hote)
        if reponse is None:
            return None
        info = reponse.corps.get("jobPostingInfo") or {}
        morceaux = parties.path.split("/")  # /wday/cxs/<tenant>/<site>/job/...
        endpoint = _Endpoint(hote, morceaux[3], morceaux[4])
        publique = endpoint.url_publique("/" + "/".join(morceaux[5:]))
        reference = analyser_url(publique)
        if reference is None or reference.cle_ats is None or not info.get("title"):
            raise ErreurSite(f"Workday : détail illisible chez {hote}")
        pays = ((info.get("country") or {}).get("descriptor") or "").strip()
        ville = (info.get("location") or "").strip()
        lieu = ", ".join(p for p in (ville, pays) if p)
        texte = html_en_texte(info.get("jobDescription") or "")
        publication = lire_date(info.get("startDate"))
        return OffreAts(
            cle_ats=reference.cle_ats,
            intitule=info["title"],
            entreprise=entreprise,
            lieu=lieu,
            contrat=None,  # Workday n'a pas de champ de contrat commun aux tenants
            teletravail=teletravail_depuis_libelle(info.get("remoteType"))
            or deduire_teletravail(lieu=lieu, intitule=info["title"]),
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=info.get("externalUrl") or publique,
            publiee_le=publication,
            premiere_publication_le=publication,
        )

    @staticmethod
    def _lire(reponse: Reponse, hote: str) -> Reponse | None:
        """La réponse 200 en JSON, `None` sur un 404, `ErreurSite` sinon."""
        if reponse.statut == 404:
            return None
        if reponse.statut != 200 or not isinstance(reponse.corps, dict):
            raise ErreurSite(f"Workday : statut {reponse.statut} ou réponse illisible chez {hote}")
        return reponse
