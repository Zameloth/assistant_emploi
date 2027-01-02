"""Adaptateurs des API publiques des ATS.

Chaque adaptateur connaît l'URL et la forme des réponses d'un ATS, et les ramène à `OffreAts`.
Ils parlent à un `Client` : en test, `ClientEnregistre` rejoue des réponses enregistrées.
"""

import json
import logging
import re
from datetime import UTC, datetime
from html.parser import HTMLParser

from assistant_emploi.collecte.ats.client import Client, Reponse
from assistant_emploi.collecte.ats.port import (
    Ats,
    BoardInconnu,
    ErreurAts,
    OffreAts,
    Options,
    QuestionAts,
    Teletravail,
    question_libre,
)
from assistant_emploi.collecte.ats.texte import (
    deduire_teletravail,
    html_echappe_en_texte,
    html_en_texte,
    normaliser_contrat,
    teletravail_depuis_drapeaux,
    teletravail_depuis_libelle,
)
from assistant_emploi.collecte.url import construire_cle_ats
from assistant_emploi.texte import detecter_langue

logger = logging.getLogger(__name__)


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

    def questions(self, slug: str, id_offre: str) -> list[QuestionAts] | None:
        """Par défaut, l'ATS ne publie pas les Questions de formulaire de ses Offres."""
        return []

    def _get_board(self, url: str, slug: str) -> Reponse:
        reponse = self._get(url)
        if reponse is None:
            raise BoardInconnu(f"{self.nom} : board {slug!r} inconnu")
        return reponse

    def _offre(
        self,
        slug: str,
        identifiant: str,
        *,
        intitule: str,
        entreprise: str,
        lieu: str,
        contrat_brut: str | None,
        teletravail: Teletravail | None,
        texte: str,
        url_candidature: str,
        publiee_le: object = None,
        premiere_publication_le: object = ...,
    ) -> OffreAts:
        """Construit l'`OffreAts` : clé, contrat, langue et repli du télétravail sont communs.

        `publiee_le` peut être une date de mise à jour ; `premiere_publication_le` est la vraie
        date de publication. Omise, elle vaut `publiee_le` : l'ATS ne date qu'une publication."""
        return OffreAts(
            cle_ats=construire_cle_ats(self.nom, slug, identifiant),
            intitule=intitule,
            entreprise=entreprise,
            lieu=lieu,
            contrat=normaliser_contrat(contrat_brut),
            # Le corps du texte n'est pas lu : « remote-first » peut décrire l'entreprise, pas le
            # poste. Seuls un champ structuré, le lieu ou l'intitulé sont stockés ; le modèle lit
            # le texte.
            teletravail=teletravail or deduire_teletravail(lieu=lieu, intitule=intitule),
            texte=texte,
            langue=detecter_langue(texte),
            url_candidature=url_candidature,
            publiee_le=lire_date(publiee_le),
            premiere_publication_le=lire_date(
                publiee_le if premiere_publication_le is ... else premiere_publication_le
            ),
        )

    def _recuperer_dans_le_board(
        self, slug: str, id_offre: str, entreprise: str | None
    ) -> OffreAts | None:
        """Pour les ATS sans endpoint par ID : on lit le board et on y cherche l'Offre."""
        cle = construire_cle_ats(self.nom, slug, id_offre)
        offres = self.lister(slug, entreprise=entreprise)  # type: ignore[attr-defined]
        return next((o for o in offres if o.cle_ats == cle), None)


class Greenhouse(_Adaptateur):
    nom = "greenhouse"
    _BASE = "https://boards-api.greenhouse.io/v1/boards"
    _LIBRES = frozenset({"textarea"})
    """Les champs à réponse rédigée. Les `input_text` sont des champs factuels courts (employeur
    actuel, ville, prénom d'usage), les fichiers non plus."""
    _CHOIX = frozenset({"multi_value_single_select", "multi_value_multi_select"})

    def questions(self, slug: str, id_offre: str) -> list[QuestionAts] | None:
        """Les questions propres à l'Offre (champs `question_*`), à réponse libre ou à choix. Les
        questionnaires de diversité sont à part dans l'API (`compliance`,
        `demographic_questions`) : ils ne sont pas lus."""
        reponse = self._get(f"{self._BASE}/{slug}/jobs/{id_offre}?questions=true")
        if reponse is None:
            return None
        questions = []
        for brute in reponse.corps.get("questions") or []:
            champs = [
                c
                for c in brute.get("fields") or []
                if c["name"].startswith("question_") and c["type"] in self._LIBRES | self._CHOIX
            ]
            libelle = (brute.get("label") or "").strip()
            if len(champs) != 1 or not libelle:
                continue
            [champ] = champs
            choix = None
            if champ["type"] in self._CHOIX:
                choix = Options(
                    tuple(v["label"] for v in champ.get("values") or []),
                    multiple=champ["type"] == "multi_value_multi_select",
                )
            elif not question_libre(libelle):
                continue
            questions.append(
                QuestionAts(
                    cle=f"{self.nom}:{champ['name']}",
                    question=libelle,
                    obligatoire=bool(brute.get("required")),
                    choix=choix,
                )
            )
        return questions

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        reponse = self._get_board(f"{self._BASE}/{slug}/jobs?content=true", slug)
        return [self._normaliser(slug, o, entreprise) for o in reponse.corps["jobs"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        reponse = self._get(f"{self._BASE}/{slug}/jobs/{id_offre}")
        if reponse is None:
            return None
        return self._normaliser(slug, reponse.corps, entreprise)

    def _normaliser(self, slug: str, offre_brute: dict, entreprise: str | None) -> OffreAts:
        # `metadata` est le plus souvent `null` : ni le contrat ni le mode de travail ne sont alors
        # connus.
        metadonnees = offre_brute.get("metadata") or []

        def valeur(nom: str) -> str | None:
            return next((m["value"] for m in metadonnees if re.search(nom, m["name"], re.I)), None)

        contrat = valeur(r"contrat|contract|employment")
        return self._offre(
            slug,
            str(offre_brute["id"]),
            intitule=offre_brute["title"],
            entreprise=offre_brute.get("company_name") or entreprise or slug,
            lieu=(offre_brute.get("location") or {}).get("name") or "",
            contrat_brut=contrat,
            teletravail=teletravail_depuis_libelle(valeur(r"workplace")),
            texte=html_echappe_en_texte(offre_brute.get("content") or ""),
            url_candidature=offre_brute["absolute_url"],
            publiee_le=offre_brute.get("updated_at") or offre_brute.get("first_published"),
            premiere_publication_le=offre_brute.get("first_published"),
        )


class _CartesLever(HTMLParser):
    """Les modèles JSON des cartes de questions du formulaire Lever : les `<input>` nommés
    `cards[<id>][baseTemplate]`, quel que soit l'ordre de leurs attributs."""

    _NOM = re.compile(r"cards\[(?P<id>[^\]]+)\]\[baseTemplate\]")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cartes: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributs = dict(attrs)
        nom = self._NOM.fullmatch(attributs.get("name") or "")
        if tag == "input" and nom:
            self.cartes.append((nom["id"], attributs.get("value") or ""))


class Lever(_Adaptateur):
    """Lever a deux instances : l'US (`api.lever.co`) et l'UE (`api.eu.lever.co`).

    Le slug ne dit pas dans quelle instance il vit : on essaie `regions` dans l'ordre.
    """

    nom = "lever"
    _HOTES = {"us": "api.lever.co", "eu": "api.eu.lever.co"}
    _FORMULAIRES = {"us": "jobs.lever.co", "eu": "jobs.eu.lever.co"}
    _LIBRES = frozenset({"text", "textarea"})

    def questions(self, slug: str, id_offre: str) -> list[QuestionAts] | None:
        """Les questions libres des cartes du formulaire public de l'Offre : l'API des
        postings ne les publie pas, la page du formulaire porte le modèle JSON de chaque
        carte (`cards[<id>][baseTemplate]`)."""
        for region in self._regions:
            reponse = self._get(f"https://{self._FORMULAIRES[region]}/{slug}/{id_offre}/apply")
            if reponse is not None:
                return self._questions_du_formulaire(reponse.texte)
        return None

    def _questions_du_formulaire(self, page: str) -> list[QuestionAts]:
        """Une carte illisible (JSON invalide, sans identifiant) est journalisée et ignorée :
        les autres gardent leurs questions."""
        lecteur = _CartesLever()
        lecteur.feed(page)
        questions = []
        for nom, brut in lecteur.cartes:
            try:
                modele = json.loads(brut)
                id_carte = modele["id"]
                champs = list(modele.get("fields") or [])
            except (json.JSONDecodeError, KeyError, TypeError) as erreur:
                logger.warning("lever : carte %s illisible, ignorée (%s)", nom, erreur)
                continue
            for rang, champ in enumerate(champs):
                libelle = (champ.get("text") or "").strip()
                if champ.get("type") in self._LIBRES and question_libre(libelle):
                    questions.append(
                        QuestionAts(
                            cle=f"{self.nom}:{id_carte}:{champ.get('id') or rang}",
                            question=libelle,
                            obligatoire=bool(champ.get("required")),
                        )
                    )
        return questions

    def __init__(self, client: Client, regions: tuple[str, ...] = ("us", "eu")) -> None:
        super().__init__(client)
        self._regions = regions

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        for region in self._regions:
            reponse = self._get(f"https://{self._HOTES[region]}/v0/postings/{slug}?mode=json")
            if reponse is not None:
                return [self._normaliser(slug, o, entreprise) for o in reponse.corps]
        raise BoardInconnu(f"lever : board {slug!r} inconnu")

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        for region in self._regions:
            reponse = self._get(f"https://{self._HOTES[region]}/v0/postings/{slug}/{id_offre}")
            if reponse is not None:
                return self._normaliser(slug, reponse.corps, entreprise)
        return None

    def _normaliser(self, slug: str, offre_brute: dict, entreprise: str | None) -> OffreAts:
        categories = offre_brute.get("categories") or {}
        parties = [offre_brute.get("descriptionPlain") or ""]
        for liste in offre_brute.get("lists") or []:
            parties.append(f"{liste['text'].strip()}\n{html_en_texte(liste['content'])}")
        parties.append(offre_brute.get("additionalPlain") or "")
        return self._offre(
            slug,
            offre_brute["id"],
            intitule=offre_brute["text"],
            entreprise=entreprise or slug,
            lieu=categories.get("location") or "",
            contrat_brut=categories.get("commitment"),
            teletravail=teletravail_depuis_libelle(offre_brute.get("workplaceType")),
            texte="\n\n".join(p.strip() for p in parties if p.strip()),
            url_candidature=offre_brute.get("applyUrl") or offre_brute["hostedUrl"],
            publiee_le=offre_brute.get("createdAt"),
        )


class Ashby(_Adaptateur):
    """Ashby n'a pas d'endpoint par ID : on lit le board et on y cherche l'Offre."""

    nom = "ashby"
    _BASE = "https://api.ashbyhq.com/posting-api/job-board"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        reponse = self._get_board(f"{self._BASE}/{slug}", slug)
        return [
            self._normaliser(slug, o, entreprise)
            for o in reponse.corps["jobs"]
            if o.get("isListed", True)
        ]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        return self._recuperer_dans_le_board(slug, id_offre, entreprise)

    def _normaliser(self, slug: str, offre_brute: dict, entreprise: str | None) -> OffreAts:
        texte = offre_brute.get("descriptionPlain") or html_en_texte(
            offre_brute.get("descriptionHtml") or ""
        )
        # `isRemote` n'est pas lu : il couvre aussi le télétravail partiel.
        teletravail = teletravail_depuis_libelle(offre_brute.get("workplaceType"))
        return self._offre(
            slug,
            offre_brute["id"],
            intitule=offre_brute["title"],
            entreprise=entreprise or slug,
            lieu=offre_brute.get("location") or "",
            contrat_brut=offre_brute.get("employmentType"),
            teletravail=teletravail,
            texte=texte,
            url_candidature=offre_brute.get("applyUrl") or offre_brute["jobUrl"],
            publiee_le=offre_brute.get("publishedAt"),
        )


class SmartRecruiters(_Adaptateur):
    """La liste n'a pas les descriptions : chaque Offre est relue par son détail.

    Un slug inconnu répond 200 avec `totalFound: 0`, jamais 404 : une liste vide lève donc
    `BoardInconnu`, distinct d'une `ErreurAts` (statut inattendu). Les gros comptes dépassent
    mille Offres dans le monde : `lister` filtre par pays (`fr` par défaut) pour limiter les
    appels de détail.
    """

    nom = "smartrecruiters"
    _BASE = "https://api.smartrecruiters.com/v1/companies"
    _PAGE = 100
    _SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")

    def lister(
        self, slug: str, *, entreprise: str | None = None, pays: str | None = "fr"
    ) -> list[OffreAts]:
        """Les Offres du pays `pays` (code ISO), ou de tout le board si `pays` est `None`."""
        ids: list[str] = []
        while True:
            url = f"{self._BASE}/{slug}/postings?limit={self._PAGE}&offset={len(ids)}"
            if pays:
                url += f"&country={pays.lower()}"
            reponse = self._get(url)
            page = [p["id"] for p in reponse.corps["content"]] if reponse else []
            if not page:
                if ids:  # une page suivante vide ou en 404 : la liste est tronquée
                    raise ErreurAts(f"smartrecruiters : liste tronquée de {slug!r} ({len(ids)})")
                break
            ids += page
            if len(ids) >= reponse.corps["totalFound"]:
                break
        if not ids:
            raise BoardInconnu(f"smartrecruiters : board {slug!r} inconnu ou vide")
        offres = (self.recuperer(slug, id_offre, entreprise=entreprise) for id_offre in ids)
        return [offre for offre in offres if offre is not None]

    def publie(self, slug: str) -> bool:
        """Vrai si le board publie au moins une Offre, tous pays confondus (un seul appel)."""
        reponse = self._get(f"{self._BASE}/{slug}/postings?limit=1&offset=0")
        return bool(reponse and reponse.corps.get("totalFound"))

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        reponse = self._get(f"{self._BASE}/{slug}/postings/{id_offre}")
        if reponse is None:
            return None
        offre_brute = reponse.corps
        sections = (offre_brute.get("jobAd") or {}).get("sections") or {}
        texte = "\n\n".join(
            html_en_texte(sections[nom]["text"])
            for nom in self._SECTIONS
            if sections.get(nom) and sections[nom].get("text")
        )
        localisation = offre_brute.get("location") or {}
        return self._offre(
            slug,
            offre_brute["id"],
            intitule=offre_brute["name"],
            entreprise=(offre_brute.get("company") or {}).get("name") or entreprise or slug,
            lieu=localisation.get("fullLocation") or localisation.get("city") or "",
            # `id` (`permanent`, `contract`…) et non `label` (« Full-time »).
            contrat_brut=(offre_brute.get("typeOfEmployment") or {}).get("id"),
            teletravail=teletravail_depuis_drapeaux(hybrid=bool(localisation.get("hybrid"))),
            texte=texte,
            url_candidature=offre_brute.get("applyUrl") or offre_brute["postingUrl"],
            publiee_le=offre_brute.get("releasedDate"),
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
        return [self._normaliser(slug, o, nom) for o in corps["jobs"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        return self._recuperer_dans_le_board(slug, id_offre, entreprise)

    def _normaliser(self, slug: str, offre_brute: dict, entreprise: str) -> OffreAts:
        return self._offre(
            slug,
            offre_brute["shortcode"],
            intitule=offre_brute["title"],
            entreprise=entreprise,
            lieu=", ".join(
                p for p in (offre_brute.get(c) for c in ("city", "state", "country")) if p
            ),
            contrat_brut=offre_brute.get("employment_type"),
            teletravail=None,  # `telecommuting` couvre aussi le télétravail partiel
            texte=html_en_texte(offre_brute.get("description") or ""),
            url_candidature=offre_brute.get("application_url") or offre_brute["url"],
            publiee_le=offre_brute.get("published_on") or offre_brute.get("created_at"),
        )


class Teamtailor(_Adaptateur):
    """Flux public `jobs.json` (JSON Feed + bloc schema.org `_jobposting`), non documenté.

    Pas d'endpoint par ID : on lit le flux et on y cherche l'Offre. `items[].id` est un UUID ;
    l'ID des URL (`/jobs/<id>-<titre>`) est numérique, dans `_jobposting.identifier.value`.
    """

    nom = "teamtailor"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        corps = self._get_board(f"https://{slug}.teamtailor.com/jobs.json", slug).corps
        return [self._normaliser(slug, o, entreprise) for o in corps["items"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        return self._recuperer_dans_le_board(slug, id_offre, entreprise)

    def _normaliser(self, slug: str, offre_brute: dict, entreprise: str | None) -> OffreAts:
        schema = offre_brute.get("_jobposting") or {}
        identifiant = (schema.get("identifier") or {}).get("value") or re.search(
            r"/jobs/(\d+)", offre_brute["url"]
        ).group(1)
        lieux = schema.get("jobLocation") or []
        if isinstance(lieux, dict):
            lieux = [lieux]
        adresses = [lieu.get("address") or {} for lieu in lieux]
        type_emploi = schema.get("employmentType")
        if isinstance(type_emploi, list):
            type_emploi = type_emploi[0] if type_emploi else None
        organisation = (schema.get("hiringOrganization") or {}).get("name")
        return self._offre(
            slug,
            str(identifiant),
            intitule=offre_brute["title"],
            entreprise=(organisation or "").strip() or entreprise or slug,
            lieu=" ; ".join(
                ", ".join(a[c] for c in ("addressLocality", "addressCountry") if a.get(c))
                for a in adresses
            ),
            contrat_brut=type_emploi,
            teletravail=None,  # `TELECOMMUTE` couvre aussi le télétravail partiel
            texte=html_en_texte(offre_brute.get("content_html") or ""),
            url_candidature=offre_brute["url"],
            publiee_le=offre_brute.get("date_published") or schema.get("datePosted"),
        )


class Recruitee(_Adaptateur):
    """L'ID des URL (`/o/<slug>`) est le slug de l'Offre, que l'API accepte à la place de l'ID."""

    nom = "recruitee"

    def lister(self, slug: str, *, entreprise: str | None = None) -> list[OffreAts]:
        corps = self._get_board(f"https://{slug}.recruitee.com/api/offers/", slug).corps
        return [self._normaliser(slug, o, entreprise) for o in corps["offers"]]

    def recuperer(
        self, slug: str, id_offre: str, *, entreprise: str | None = None
    ) -> OffreAts | None:
        reponse = self._get(f"https://{slug}.recruitee.com/api/offers/{id_offre}")
        if reponse is None:
            return None
        return self._normaliser(slug, reponse.corps["offer"], entreprise)

    def _normaliser(self, slug: str, offre_brute: dict, entreprise: str | None) -> OffreAts:
        texte = "\n\n".join(
            html_en_texte(offre_brute[champ])
            for champ in ("description", "requirements")
            if offre_brute.get(champ)
        )
        return self._offre(
            slug,
            offre_brute["slug"],
            intitule=offre_brute["title"],
            entreprise=offre_brute.get("company_name") or entreprise or slug,
            lieu=offre_brute.get("location") or "",
            contrat_brut=offre_brute.get("employment_type_code"),
            teletravail=teletravail_depuis_drapeaux(
                hybrid=bool(offre_brute.get("hybrid")),
                on_site=bool(offre_brute.get("on_site")),
            ),
            texte=texte,
            url_candidature=offre_brute.get("careers_apply_url") or offre_brute["careers_url"],
            publiee_le=offre_brute.get("published_at") or offre_brute.get("updated_at"),
            premiere_publication_le=offre_brute.get("published_at"),
        )


def lire_date(valeur: object) -> datetime | None:
    """Une date d'ATS : ISO 8601 (avec ou sans heure), « 2026-11-17 15:16:17 UTC » (Recruitee)
    ou millisecondes depuis l'époque (Lever) ; en UTC. `None` si elle est absente ou illisible."""
    if isinstance(valeur, bool) or valeur is None:
        return None
    if isinstance(valeur, int | float):
        return datetime.fromtimestamp(valeur / 1000, UTC)
    if not isinstance(valeur, str):
        return None
    texte = valeur.strip().removesuffix(" UTC").replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(texte)
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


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
