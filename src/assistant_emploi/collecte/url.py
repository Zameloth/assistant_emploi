"""Analyseur d'URL : reconnaît les ATS supportés et les IDs des Sources."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse


@dataclass(frozen=True)
class ReferenceUrl:
    """Ce qu'une URL d'Offre permet d'identifier.

    `source` nomme la Source de l'Apparition (`greenhouse`, `linkedin`…).
    `cle_ats` vaut `ats:slug:id` pour un ATS supporté, `cle_source` vaut `source:id` pour
    une Source (LinkedIn, Indeed).
    """

    source: str
    cle_ats: str | None = None
    cle_source: str | None = None


def _ats(source: str, slug: str, identifiant: str) -> ReferenceUrl:
    return ReferenceUrl(source=source, cle_ats=f"ats:{slug.lower()}:{identifiant}")


def _sous_domaine(hote: str, suffixe: str) -> str | None:
    """Premier label devant `suffixe` (`acme.teamtailor.com` donne `acme`)."""
    if not hote.endswith("." + suffixe):
        return None
    return hote.removesuffix("." + suffixe).split(".")[0]


def _est_domaine(hote: str, domaine: str) -> bool:
    return hote == domaine or hote.endswith("." + domaine)


def analyser_url(url: str) -> ReferenceUrl | None:
    """Reconnaît l'ATS ou la Source d'une URL d'Offre ; `None` si elle est inconnue."""
    parsed = urlparse(url.strip())
    hote = (parsed.hostname or "").lower()
    chemin = parsed.path
    requete = parse_qs(parsed.query)

    if _est_domaine(hote, "greenhouse.io"):
        m = re.match(r"^/([^/]+)/jobs/(\d+)", chemin)
        return _ats("greenhouse", m[1], m[2]) if m else None
    if _est_domaine(hote, "lever.co"):
        m = re.match(r"^/([^/]+)/([0-9a-f-]{36})(?:/|$)", chemin, re.IGNORECASE)
        return _ats("lever", m[1], m[2]) if m else None
    if hote == "jobs.ashbyhq.com":
        m = re.match(r"^/([^/]+)/([0-9a-f-]{36})(?:/|$)", chemin, re.IGNORECASE)
        return _ats("ashby", m[1], m[2]) if m else None
    if _est_domaine(hote, "smartrecruiters.com"):
        m = re.match(r"^/([^/]+)/(\d+)", chemin)
        return _ats("smartrecruiters", m[1], m[2]) if m else None
    if hote == "apply.workable.com":
        m = re.match(r"^/([^/]+)/j/([A-Za-z0-9]+)", chemin)
        return _ats("workable", m[1], m[2]) if m else None
    if (slug := _sous_domaine(hote, "teamtailor.com")) is not None:
        m = re.match(r"^(?:/[a-z]{2}(?:-[A-Za-z]{2})?)?/jobs/(\d+)", chemin)
        return _ats("teamtailor", slug, m[1]) if m else None
    if (slug := _sous_domaine(hote, "recruitee.com")) is not None:
        m = re.match(r"^/o/([^/]+)", chemin)
        return _ats("recruitee", slug, m[1]) if m else None
    if (slug := _sous_domaine(hote, "myworkdayjobs.com")) is not None:
        # Le dernier segment est `Titre_R-102345` ; l'ID est ce qui suit le dernier `_`.
        m = re.search(r"/job/.+/[^/]*_([^/_]+)/?$", chemin)
        return _ats("workday", slug, m[1]) if m else None

    if _est_domaine(hote, "linkedin.com"):
        m = re.match(r"^/jobs/view/(?:[^/?]*-)?(\d+)/?$", chemin)
        identifiant = m[1] if m else next(iter(requete.get("currentJobId", [])), None)
        if identifiant and identifiant.isdigit():
            return ReferenceUrl(source="linkedin", cle_source=f"linkedin:{identifiant}")
        return None
    if _est_domaine(hote, "indeed.com"):
        identifiant = next(iter(requete.get("jk", []) or requete.get("vjk", [])), None)
        if identifiant:
            return ReferenceUrl(source="indeed", cle_source=f"indeed:{identifiant}")
        return None
    return None
