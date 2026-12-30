"""Analyseur d'URL : reconnaît les ATS supportés et les IDs des Sources."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlunparse


@dataclass(frozen=True)
class ReferenceUrl:
    """Ce qu'une URL d'Offre permet d'identifier.

    `source` nomme la Source de l'Apparition (`greenhouse`, `linkedin`…).
    `cle_ats` vaut `<ats>:<slug>:<id>` pour un ATS supporté (le nom de l'ATS évite les
    collisions entre deux ATS au même slug et au même ID), `cle_source` vaut `<source>:<id>`
    pour une Source (LinkedIn, Indeed, HelloWork).
    """

    source: str
    cle_ats: str | None = None
    cle_source: str | None = None

    @property
    def slug(self) -> str | None:
        """Le slug de l'entreprise chez l'ATS (celui de `cle_ats`)."""
        return self.cle_ats.split(":", 2)[1] if self.cle_ats else None

    @property
    def id_source(self) -> str | None:
        """L'ID de l'Offre chez sa Source (celui de `cle_source`)."""
        return self.cle_source.split(":", 1)[1] if self.cle_source else None

    @property
    def id_offre(self) -> str | None:
        """L'ID de l'Offre chez l'ATS (celui de `cle_ats`)."""
        return self.cle_ats.split(":", 2)[2] if self.cle_ats else None


_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_OFFRE_UUID = rf"/(?P<slug>[^/]+)/(?P<id>{_UUID})(?:/|$)"

# (ATS, regex sur `host + path`) ; les groupes `slug` et `id` font la clé `<ats>:<slug>:<id>`.
_ATS: list[tuple[str, str]] = [
    ("greenhouse", r"^(?:[\w-]+\.)*greenhouse\.io/(?P<slug>[^/]+)/jobs/(?P<id>\d+)"),
    ("lever", rf"^jobs(?:\.eu)?\.lever\.co{_OFFRE_UUID}"),
    ("ashby", rf"^jobs\.ashbyhq\.com{_OFFRE_UUID}"),
    ("smartrecruiters", r"^(?:[\w-]+\.)*smartrecruiters\.com/(?P<slug>[^/]+)/(?P<id>\d+)"),
    ("workable", r"^apply\.workable\.com/(?P<slug>[^/]+)/j/(?P<id>[A-Za-z0-9]+)"),
    (
        "teamtailor",
        r"^(?P<slug>[^./]+)\.teamtailor\.com(?:/[a-z]{2}(?:-[a-z]{2})?)?/jobs/(?P<id>\d+)",
    ),
    ("recruitee", r"^(?P<slug>[^./]+)\.recruitee\.com/o/(?P<id>[^/]+)"),
    (
        "workday",
        # `Titre_REQ_12345` : le titre n'a pas de `_`, l'ID est tout ce qui suit le premier.
        r"^(?P<slug>[^./]+)\.(?:[\w-]+\.)?myworkdayjobs\.com/(?:.+/)?job/(?:[^/]+/)+"
        r"[^/_]*_(?P<id>[^/]+?)(?:/apply)?/?$",
    ),
]

# Les UUID de ces ATS sont insensibles à la casse.
_ID_EN_MINUSCULES = {"lever", "ashby"}

# Chemin des URL LinkedIn ; sinon l'ID vient du paramètre `currentJobId`.
_LINKEDIN_CHEMIN = re.compile(r"^/(?:comm/)?jobs/view/(?:[^/?]*-)?(\d+)/?$")
# Chemin d'une Offre HelloWork, où mène le lien de suivi de ses emails d'alerte.
_HELLOWORK_CHEMIN = re.compile(r"^/fr-fr/emplois/(\d+)\.html$")
# Chemin d'une Offre France Travail (`candidat.francetravail.fr/offres/recherche/detail/<id>`).
_FRANCE_TRAVAIL_CHEMIN = re.compile(r"^/offres/recherche/detail/([0-9A-Za-z]+)/?$")
# Chemin d'une Offre Welcome to the Jungle (WTTJ) : `/<langue>/companies/<entreprise>/jobs/<slug>`,
# où mène le lien de suivi de ses emails (la page elle-même n'est jamais chargée).
_WTTJ_CHEMIN = re.compile(r"^/[a-z]{2}/companies/([^/]+)/jobs/([^/]+)/?$", re.IGNORECASE)
# Chemins des Offres des sites carrière de cinq grands groupes, où mènent leurs emails d'alerte
# (aucun n'est un ATS supporté : leur clé est une clé de Source).
# Orange : la référence, éventuellement suivie du slug du titre (où mène la redirection des emails).
_ORANGE_CHEMIN = re.compile(r"^/fr/fr/job/(IOS-\d{4}-\d+)(?:/[^/]*)?/?$", re.IGNORECASE)
# Thales : la référence, puis le slug du titre (où mène la redirection des emails).
_THALES_CHEMIN = re.compile(r"^/fr/fr/job/(R\d+)(?:/[^/]*)?/?$", re.IGNORECASE)
# TotalEnergies : la langue, le slug du titre, puis l'ID (où mène la redirection des emails).
_TOTALENERGIES_CHEMIN = re.compile(
    r"^/[a-z]{2}_[a-z]{2}/careers/JobDetail/[^/]+/(\d+)/?$", re.IGNORECASE
)
_CREDIT_AGRICOLE_CHEMIN = re.compile(r"^/fr/[^/]+/(\d{4}-\d+)/?$")
LOREAL_TENANT = "3456"
"""L'identifiant de L'Oréal dans le moteur de carrières de son site : il précède l'ID de l'Offre
dans le chemin (`/fr/emploi/<ville>/<slug>/3456/<id>`), et distingue ses Offres de celles d'un
autre site du même moteur."""
_LOREAL_CHEMIN = re.compile(rf"^/fr/emploi/[^/]+/[^/]+/{LOREAL_TENANT}/(\d+)/?$")


_HOTES_WTTJ = {"welcometothejungle.com", "www.welcometothejungle.com"}
_HOTE_THALES = "careers.thalesgroup.com"
_HOTE_TOTALENERGIES = "jobs.totalenergies.com"
_RELAIS_TOTALENERGIES = "/ltrk/"
"""Le relais de suivi des emails de TotalEnergies, sur l'hôte même de ses Offres."""


def construire_cle_ats(ats: str, slug: str, identifiant: str) -> str:
    """La clé `<ats>:<slug>:<id>`, seule façon de la construire (URL ou réponse d'une API)."""
    if ats in _ID_EN_MINUSCULES:
        identifiant = identifiant.lower()
    return f"{ats}:{slug.lower()}:{identifiant}"


def _ats(host: str, path: str) -> ReferenceUrl | None:
    cible = host + path
    for ats, motif in _ATS:
        m = re.match(motif, cible, re.IGNORECASE)
        if m:
            return ReferenceUrl(source=ats, cle_ats=construire_cle_ats(ats, m["slug"], m["id"]))
    return None


def _est_domaine(host: str, domaine: str) -> bool:
    return host == domaine or host.endswith("." + domaine)


def analyser_url(url: str) -> ReferenceUrl | None:
    """Reconnaît l'ATS ou la Source d'une URL d'Offre ; `None` si elle est inconnue."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path
    query = parse_qs(parsed.query)

    if _est_domaine(host, "greenhouse.io") and path == "/embed/job_app":
        # Offre embarquée : `?for=<slug>&token=<id>`.
        slug, token = query.get("for", [""])[0], query.get("token", [""])[0]
        path = f"/{slug}/jobs/{token}"

    if (reference := _ats(host, path)) is not None:
        return reference

    if _est_domaine(host, "linkedin.com"):
        m = _LINKEDIN_CHEMIN.match(path)
        identifiant = m[1] if m else next(iter(query.get("currentJobId", [])), None)
        if identifiant and identifiant.isdigit():
            return ReferenceUrl(source="linkedin", cle_source=f"linkedin:{identifiant}")
    if _est_domaine(host, "indeed.com"):
        identifiant = next(iter(query.get("jk", []) or query.get("vjk", [])), None)
        if identifiant:
            return ReferenceUrl(source="indeed", cle_source=f"indeed:{identifiant}")
    if host in {"hellowork.com", "www.hellowork.com"} and (m := _HELLOWORK_CHEMIN.match(path)):
        return ReferenceUrl(source="hellowork", cle_source=f"hellowork:{m[1]}")
    if host == "candidat.francetravail.fr" and (m := _FRANCE_TRAVAIL_CHEMIN.match(path)):
        return ReferenceUrl(source="francetravail", cle_source=f"francetravail:{m[1]}")
    if host in {"orange.jobs", "www.orange.jobs"} and (m := _ORANGE_CHEMIN.match(path)):
        return ReferenceUrl(source="orange", cle_source=f"orange:{m[1].upper()}")
    if host == _HOTE_THALES and (m := _THALES_CHEMIN.match(path)):
        return ReferenceUrl(source="thales", cle_source=f"thales:{m[1].upper()}")
    if host == _HOTE_TOTALENERGIES and (m := _TOTALENERGIES_CHEMIN.match(path)):
        return ReferenceUrl(source="totalenergies", cle_source=f"totalenergies:{m[1]}")
    if _est_domaine(host, "groupecreditagricole.jobs") and (
        m := _CREDIT_AGRICOLE_CHEMIN.match(path)
    ):
        return ReferenceUrl(source="credit_agricole", cle_source=f"credit_agricole:{m[1]}")
    if host == "careers.loreal.com" and (m := _LOREAL_CHEMIN.match(path)):
        return ReferenceUrl(source="loreal", cle_source=f"loreal:{m[1]}")
    if host in _HOTES_WTTJ and (m := _WTTJ_CHEMIN.match(path)):
        return ReferenceUrl(source="wttj", cle_source=f"wttj:{m[1].lower()}/{m[2].lower()}")
    return None


def analyser_url_ou_rien(url: str) -> ReferenceUrl | None:
    """`analyser_url`, où une URL mal formée ne révèle rien au lieu de lever `ValueError`."""
    try:
        return analyser_url(url)
    except ValueError:
        return None


_SOURCE_REFUSEE = re.compile(
    r"(^|\.)(linkedin|indeed|hellowork|welcometothejungle)\.[a-z]{2,3}(\.[a-z]{2})?$"
)
# L'extension du domaine est courte : `linkedin.teamtailor.com` est la page d'un ATS.


def est_sur_une_source_refusee(url: str) -> bool:
    """L'URL est sur LinkedIn, Indeed, HelloWork ou WTTJ, Offre ou non : leurs pages ne se
    rattachent pas à une Offre (#152)."""
    hote = (urlparse(url.strip()).hostname or "").rstrip(".").lower()
    return _SOURCE_REFUSEE.search(hote) is not None


_HOTES_D_OFFRES = {
    "hellowork.com",
    "www.hellowork.com",
    _HOTE_THALES,
    _HOTE_TOTALENERGIES,
} | _HOTES_WTTJ
"""Les hôtes où une Source publie ses Offres, et où mènent les liens de suivi de ses emails."""


def est_relais_de_suivi(url: str) -> bool:
    """L'URL est un relais de suivi posé sur l'hôte même des Offres : son seul rôle est de
    rediriger vers l'Offre."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    return host == _HOTE_TOTALENERGIES and parsed.path.startswith(_RELAIS_TOTALENERGIES)


def est_hote_d_offres(url: str) -> bool:
    """L'URL est sur un hôte où une Source publie ses Offres (`hellowork.com`, pas le
    sous-domaine de ses emails) : si `analyser_url` ne la reconnaît pas, ce n'est pas une Offre
    (l'accueil où mène un lien expiré), et la résolution d'un lien de suivi s'y arrête. Le relais
    de suivi de TotalEnergies (`/ltrk/`) fait exception : il redirige vers l'Offre."""
    host = (urlparse(url.strip()).hostname or "").lower()
    return host in _HOTES_D_OFFRES and not est_relais_de_suivi(url)


_PARAMETRES_DE_SUIVI = ("utm_",)
_PARAMETRES_DE_SUIVI_EXACTS = {"gclid", "fbclid", "trk", "trackingid"}


_HOTES_A_IDENTIFIANT_DE_COMPTE = {_HOTE_THALES, _HOTE_TOTALENERGIES}
"""Les sites carrière dont l'URL où mènent les emails porte un identifiant propre au compte
(`userId` chez Thales, `uid` chez TotalEnergies)."""


def _est_sur_un_site_a_identifiant_de_compte(url: str) -> bool:
    """Même sans schéma (`careers.thalesgroup.com/…`), comme une URL peut être collée à la main."""
    url = url.strip()
    morceaux = urlparse(url if "//" in url.split("?")[0] else f"//{url}")
    return (morceaux.hostname or "").rstrip(".").lower() in _HOTES_A_IDENTIFIANT_DE_COMPTE


def url_sans_identifiant_de_compte(url: str) -> str:
    """L'URL telle qu'elle peut être gardée ou journalisée : une URL du site carrière de Thales
    ou de TotalEnergies est réduite à son chemin (`normaliser_url`), car celle où mènent ses emails
    porte un identifiant propre au compte (`userId`, `uid`) ; toute autre URL est rendue telle
    quelle. Le jeton d'un relais `/ltrk/`, dans le chemin, reste : il faut le suivre pour trouver
    l'Offre (`LiensDeSuivi`, qui ne cite que l'hôte)."""
    return normaliser_url(url) if _est_sur_un_site_a_identifiant_de_compte(url) else url


def normaliser_url(url: str) -> str:
    """URL comparable : sans fragment ni paramètres de suivi, hôte en minuscules. Une Offre WTTJ
    perd toute sa requête (son ID est dans le chemin ; `sp_ref`, `q`, `o`… varient entre l'URL d'un
    email et celle collée depuis le navigateur) et est toujours en https sur l'hôte `www`. Une URL
    du site carrière de Thales ou de TotalEnergies, Offre ou non, perd aussi toute sa requête : elle
    peut porter un identifiant de compte (`userId`, `uid`)."""
    parsed = urlparse(url.strip())
    reference = analyser_url(url)
    if reference is not None and reference.source == "wttj":
        parsed = parsed._replace(scheme="https", netloc="www.welcometothejungle.com", query="")
    elif _est_sur_un_site_a_identifiant_de_compte(url):
        parsed = parsed._replace(query="")
    parametres = [
        (cle, valeur)
        for cle, valeur in parse_qsl(parsed.query, keep_blank_values=True)
        if not cle.lower().startswith(_PARAMETRES_DE_SUIVI)
        and cle.lower() not in _PARAMETRES_DE_SUIVI_EXACTS
    ]
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            "",
            urlencode(sorted(parametres)),
            "",
        )
    )
