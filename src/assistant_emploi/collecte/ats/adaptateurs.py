"""Adaptateurs des API publiques des ATS."""

from assistant_emploi.collecte.ats.client import Client, Reponse
from assistant_emploi.collecte.ats.modele import Ats, BoardInconnu, ErreurAts, OffreAts
from assistant_emploi.collecte.ats.texte import (
    deduire_teletravail,
    detecter_langue,
    html_echappe_en_texte,
    html_en_texte,
    normaliser_contrat,
)


class _Adaptateur:
    nom: str

    def __init__(self, client: Client) -> None:
        self._client = client

    def _get(self, url: str) -> Reponse | None:
        """La réponse 200, `None` sur un 404, `ErreurAts` sur tout autre statut."""
        reponse = self._client.get(self.nom, url)
        if reponse.statut == 404:
            return None
        if reponse.statut != 200:
            raise ErreurAts(f"{self.nom} : statut {reponse.statut} sur {url}")
        return reponse

    def _get_board(self, url: str, slug: str) -> Reponse:
        reponse = self._get(url)
        if reponse is None:
            raise BoardInconnu(f"{self.nom} : board {slug!r} inconnu")
        return reponse


class Greenhouse(_Adaptateur):
    nom = "greenhouse"
    _BASE = "https://boards-api.greenhouse.io/v1/boards"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        reponse = self._get_board(f"{self._BASE}/{slug}/jobs?content=true", slug)
        return [self._normaliser(slug, j, entreprise) for j in reponse.corps["jobs"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        reponse = self._get(f"{self._BASE}/{slug}/jobs/{id_offre}")
        if reponse is None:
            return None
        return self._normaliser(slug, reponse.corps, entreprise)

    def _normaliser(self, slug: str, job: dict, entreprise: str | None) -> OffreAts:
        texte = html_echappe_en_texte(job.get("content") or "")
        lieu = (job.get("location") or {}).get("name") or ""
        contrat = next(
            (
                m["value"]
                for m in job.get("metadata") or []
                if "contrat" in m["name"].lower() or "employment" in m["name"].lower()
            ),
            None,
        )
        return OffreAts(
            cle_ats=f"greenhouse:{slug.lower()}:{job['id']}",
            intitule=job["title"],
            entreprise=job.get("company_name") or entreprise or slug,
            lieu=lieu,
            contrat=normaliser_contrat(contrat),
            teletravail=deduire_teletravail(lieu, texte),
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=job["absolute_url"],
        )


class Lever(_Adaptateur):
    """Lever a deux instances : l'US (`api.lever.co`) et l'UE (`api.eu.lever.co`).

    Le slug ne dit pas dans quelle instance il vit : on essaie `regions` dans l'ordre.
    """

    nom = "lever"
    _HOTES = {"us": "api.lever.co", "eu": "api.eu.lever.co"}

    def __init__(self, client: Client, regions: tuple[str, ...] = ("us", "eu")) -> None:
        super().__init__(client)
        self._regions = regions

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        for region in self._regions:
            reponse = self._get(f"https://{self._HOTES[region]}/v0/postings/{slug}?mode=json")
            if reponse is not None:
                return [self._normaliser(slug, p, entreprise) for p in reponse.corps]
        raise BoardInconnu(f"lever : board {slug!r} inconnu")

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        for region in self._regions:
            reponse = self._get(f"https://{self._HOTES[region]}/v0/postings/{slug}/{id_offre}")
            if reponse is not None:
                return self._normaliser(slug, reponse.corps, entreprise)
        return None

    def _normaliser(self, slug: str, poste: dict, entreprise: str | None) -> OffreAts:
        categories = poste.get("categories") or {}
        parties = [poste.get("descriptionPlain") or ""]
        for liste in poste.get("lists") or []:
            parties.append(f"{liste['text']}\n{html_en_texte(liste['content'])}")
        parties.append(poste.get("additionalPlain") or "")
        texte = "\n\n".join(p.strip() for p in parties if p.strip())
        lieu = categories.get("location") or ""
        teletravail = {"remote": "complet", "hybrid": "hybride", "on-site": "sur_site"}.get(
            poste.get("workplaceType")
        )
        return OffreAts(
            cle_ats=f"lever:{slug.lower()}:{poste['id'].lower()}",
            intitule=poste["text"],
            entreprise=entreprise or slug,
            lieu=lieu,
            contrat=normaliser_contrat(categories.get("commitment")),
            teletravail=teletravail or deduire_teletravail(lieu, texte),
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=poste.get("applyUrl") or poste["hostedUrl"],
        )


class Ashby(_Adaptateur):
    """Ashby n'a pas d'endpoint par ID : on lit le board et on y cherche l'Offre."""

    nom = "ashby"
    _BASE = "https://api.ashbyhq.com/posting-api/job-board"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        reponse = self._get_board(f"{self._BASE}/{slug}", slug)
        return [
            self._normaliser(slug, poste, entreprise)
            for poste in reponse.corps["jobs"]
            if poste.get("isListed", True)
        ]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        cle = f"ashby:{slug.lower()}:{id_offre.lower()}"
        return next((o for o in self.lister(slug, entreprise=entreprise) if o.cle_ats == cle), None)

    def _normaliser(self, slug: str, poste: dict, entreprise: str | None) -> OffreAts:
        texte = poste.get("descriptionPlain") or html_en_texte(poste.get("descriptionHtml") or "")
        lieu = poste.get("location") or ""
        teletravail = {"Remote": "complet", "Hybrid": "hybride", "OnSite": "sur_site"}.get(
            poste.get("workplaceType")
        )
        if teletravail is None and poste.get("isRemote"):
            teletravail = "complet"
        return OffreAts(
            cle_ats=f"ashby:{slug.lower()}:{poste['id'].lower()}",
            intitule=poste["title"],
            entreprise=entreprise or slug,
            lieu=lieu,
            contrat=normaliser_contrat(poste.get("employmentType")),
            teletravail=teletravail or deduire_teletravail(lieu, texte),
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=poste.get("applyUrl") or poste["jobUrl"],
        )


class SmartRecruiters(_Adaptateur):
    """La liste n'a pas les descriptions : chaque Offre est relue par son détail.

    Un slug inconnu répond 200 avec `totalFound: 0`, jamais 404 : une liste vide lève donc
    `BoardInconnu`, distinct d'une `ErreurAts` (statut inattendu).
    """

    nom = "smartrecruiters"
    _BASE = "https://api.smartrecruiters.com/v1/companies"
    _PAGE = 100
    _SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        ids: list[str] = []
        while True:
            url = f"{self._BASE}/{slug}/postings?limit={self._PAGE}&offset={len(ids)}"
            corps = self._get_board(url, slug).corps
            page = [p["id"] for p in corps["content"]]
            ids += page
            if not page or len(ids) >= corps["totalFound"]:
                break
        if not ids:
            raise BoardInconnu(f"smartrecruiters : board {slug!r} inconnu ou vide")
        offres = (self.recuperer(slug, id_offre, entreprise=entreprise) for id_offre in ids)
        return [offre for offre in offres if offre is not None]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        reponse = self._get(f"{self._BASE}/{slug}/postings/{id_offre}")
        if reponse is None:
            return None
        poste = reponse.corps
        sections = (poste.get("jobAd") or {}).get("sections") or {}
        texte = "\n\n".join(
            html_en_texte(sections[nom]["text"]) for nom in self._SECTIONS if sections.get(nom)
        )
        localisation = poste.get("location") or {}
        lieu = localisation.get("fullLocation") or localisation.get("city") or ""
        if localisation.get("remote"):
            teletravail = "complet"
        elif localisation.get("hybrid"):
            teletravail = "hybride"
        else:
            teletravail = deduire_teletravail(lieu, texte)
        return OffreAts(
            cle_ats=f"smartrecruiters:{slug.lower()}:{poste['id']}",
            intitule=poste["name"],
            entreprise=(poste.get("company") or {}).get("name") or entreprise or slug,
            lieu=lieu,
            contrat=normaliser_contrat((poste.get("typeOfEmployment") or {}).get("label")),
            teletravail=teletravail,
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=poste.get("applyUrl") or poste["postingUrl"],
        )


class Workable(_Adaptateur):
    """Widget public (non documenté) ; Workable bloque après une centaine d'appels rapprochés.

    Pas d'endpoint par ID : on lit le board (le `shortcode` est l'ID des URL).
    """

    nom = "workable"
    _BASE = "https://apply.workable.com/api/v1/widget/accounts"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        corps = self._get_board(f"{self._BASE}/{slug}?details=true", slug).corps
        nom = corps.get("name") or entreprise or slug
        return [self._normaliser(slug, poste, nom) for poste in corps["jobs"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        cle = f"workable:{slug.lower()}:{id_offre}"
        return next((o for o in self.lister(slug, entreprise=entreprise) if o.cle_ats == cle), None)

    def _normaliser(self, slug: str, poste: dict, entreprise: str) -> OffreAts:
        texte = html_en_texte(poste.get("description") or "")
        lieu = ", ".join(
            p for p in (poste.get("city"), poste.get("state"), poste.get("country")) if p
        )
        return OffreAts(
            cle_ats=f"workable:{slug.lower()}:{poste['shortcode']}",
            intitule=poste["title"],
            entreprise=entreprise,
            lieu=lieu,
            contrat=normaliser_contrat(poste.get("employment_type")),
            teletravail="complet"
            if poste.get("telecommuting")
            else deduire_teletravail(lieu, texte),
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=poste.get("application_url") or poste["url"],
        )


class Teamtailor(_Adaptateur):
    """Flux public `jobs.json` (JSON Feed + bloc schema.org `_jobposting`), non documenté.

    Pas d'endpoint par ID : on lit le flux et on y cherche l'Offre.
    """

    nom = "teamtailor"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        corps = self._get_board(f"https://{slug}.teamtailor.com/jobs.json", slug).corps
        return [self._normaliser(slug, item, entreprise) for item in corps["items"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        cle = f"teamtailor:{slug.lower()}:{id_offre}"
        return next((o for o in self.lister(slug, entreprise=entreprise) if o.cle_ats == cle), None)

    def _normaliser(self, slug: str, item: dict, entreprise: str | None) -> OffreAts:
        annonce = item.get("_jobposting") or {}
        texte = html_en_texte(item.get("content_html") or "")
        lieux = annonce.get("jobLocation") or []
        if isinstance(lieux, dict):
            lieux = [lieux]
        adresses = [(lieu.get("address") or {}) for lieu in lieux]
        lieu = " ; ".join(
            ", ".join(a[c] for c in ("addressLocality", "addressCountry") if a.get(c))
            for a in adresses
        )
        type_emploi = annonce.get("employmentType")
        if isinstance(type_emploi, list):
            type_emploi = type_emploi[0] if type_emploi else None
        teletravail = (
            "complet"
            if annonce.get("jobLocationType") == "TELECOMMUTE"
            else deduire_teletravail(lieu, texte)
        )
        return OffreAts(
            cle_ats=f"teamtailor:{slug.lower()}:{item['id']}",
            intitule=item["title"],
            entreprise=(annonce.get("hiringOrganization") or {}).get("name") or entreprise or slug,
            lieu=lieu,
            contrat=normaliser_contrat(type_emploi),
            teletravail=teletravail,
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=item["url"],
        )


class Recruitee(_Adaptateur):
    """L'ID des URL (`/o/<slug>`) est le slug de l'Offre, que l'API accepte à la place de l'ID."""

    nom = "recruitee"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        corps = self._get_board(f"https://{slug}.recruitee.com/api/offers/", slug).corps
        return [self._normaliser(slug, offre, entreprise) for offre in corps["offers"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        reponse = self._get(f"https://{slug}.recruitee.com/api/offers/{id_offre}")
        if reponse is None:
            return None
        return self._normaliser(slug, reponse.corps["offer"], entreprise)

    def _normaliser(self, slug: str, offre: dict, entreprise: str | None) -> OffreAts:
        texte = "\n\n".join(
            html_en_texte(offre[champ])
            for champ in ("description", "requirements")
            if offre.get(champ)
        )
        lieu = offre.get("location") or ""
        if offre.get("remote"):
            teletravail = "complet"
        elif offre.get("hybrid"):
            teletravail = "hybride"
        else:
            teletravail = deduire_teletravail(lieu, texte)
        return OffreAts(
            cle_ats=f"recruitee:{slug.lower()}:{offre['slug']}",
            intitule=offre["title"],
            entreprise=offre.get("company_name") or entreprise or slug,
            lieu=lieu,
            contrat=normaliser_contrat(offre.get("employment_type_code")),
            teletravail=teletravail,
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=offre.get("careers_apply_url") or offre["careers_url"],
        )


def registre_ats(client: Client) -> dict[str, Ats]:
    """Tous les adaptateurs, par nom d'ATS (le `source` de `analyser_url`)."""
    adaptateurs: list[Ats] = [
        Greenhouse(client),
        Lever(client),
        Ashby(client),
        SmartRecruiters(client),
        Workable(client),
        Teamtailor(client),
        Recruitee(client),
    ]
    return {ats.nom: ats for ats in adaptateurs}
