"""Enregistrement d'une Offre vue : déduplication, puis Offre canonique ou Apparition."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from assistant_emploi.collecte.dedup import (
    FENETRE_PAR_DEFAUT,
    OffreConnue,
    OffreEntrante,
    dedupliquer,
)
from assistant_emploi.collecte.models import AliasEntrepriseCible, Apparition, OffreCanonique
from assistant_emploi.collecte.url import (
    analyser_url,
    normaliser_url,
    url_sans_identifiant_de_compte,
)
from assistant_emploi.collecte.vocabulaire import (
    INCONNUS,
    SOURCE_MANUELLE,
    ChampsCollectes,
    Mention,
)


class InformationsManquantes(ValueError):
    """L'Offre est inconnue et il manque l'entreprise ou le titre pour la créer.

    `champs` nomme ce qui manque (`entreprise`, `titre`), pour que l'appelant le demande.
    """

    def __init__(self, champs: tuple[str, ...], message: str | None = None) -> None:
        super().__init__(message or f"{' et '.join(champs)} requis pour une Offre inconnue")
        self.champs = champs


@dataclass(frozen=True)
class Result:
    offre: OffreCanonique
    apparition: Apparition
    creee: bool


def en_utc(moment: datetime) -> datetime:
    # SQLite rend des datetimes naïfs ; on les relit comme de l'UTC.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _offres_connues(
    session: Session, entrante: OffreEntrante, fenetre: timedelta
) -> list[OffreConnue]:
    """Les seules Offres qui peuvent correspondre : même ID, même URL, ou vues dans la fenêtre.

    Seul ce que compare la déduplication est lu, jamais le texte des Apparitions : le polling
    repousse la dernière vue de chaque Offre encore publiée, si bien que la fenêtre contient
    presque toute la base, relue à chaque Offre vue (sur aspire, 41 Mo par Offre avec les
    textes, 1,5 Mo sans)."""
    deja_vue = select(Apparition.offre_id).where(
        or_(
            Apparition.cle_source == entrante.cle_source if entrante.cle_source else False,
            Apparition.url_normalisee == entrante.url if entrante.url else False,
        )
    )
    conditions = [
        OffreCanonique.id.in_(deja_vue),
        OffreCanonique.derniere_vue_le.between(
            entrante.vue_le - fenetre, entrante.vue_le + fenetre
        ),
    ]
    if entrante.cle_ats:
        conditions.append(OffreCanonique.cle_ats == entrante.cle_ats)
    candidate = or_(*conditions)
    offres = session.execute(
        select(
            OffreCanonique.id,
            OffreCanonique.entreprise,
            OffreCanonique.titre,
            OffreCanonique.ville,
            OffreCanonique.derniere_vue_le,
            OffreCanonique.cle_ats,
        )
        .where(candidate)
        .order_by(OffreCanonique.id)  # la plus ancienne candidate l'emporte, quel que soit le plan
    ).all()
    cles_source: dict[int, set[str]] = defaultdict(set)
    urls: dict[int, set[str]] = defaultdict(set)
    apparitions = session.execute(
        select(Apparition.offre_id, Apparition.cle_source, Apparition.url_normalisee).where(
            Apparition.offre_id.in_(select(OffreCanonique.id).where(candidate))
        )
    )
    for offre_id, cle_source, url_normalisee in apparitions:
        if cle_source:
            cles_source[offre_id].add(cle_source)
        if url_normalisee:
            urls[offre_id].add(url_normalisee)
    return [
        OffreConnue(
            id=offre.id,
            entreprise=offre.entreprise,
            titre=offre.titre,
            ville=offre.ville,
            derniere_vue_le=en_utc(offre.derniere_vue_le),
            cle_ats=offre.cle_ats,
            cles_source=frozenset(cles_source.get(offre.id, ())),
            urls=frozenset(urls.get(offre.id, ())),
        )
        for offre in offres
    ]


def _alias(session: Session) -> list[tuple[str, str]]:
    """Les alias d'Entreprise cible du dernier polling, chacun avec le nom de son entreprise."""
    lignes = session.execute(select(AliasEntrepriseCible.alias, AliasEntrepriseCible.nom))
    return [(alias, nom) for alias, nom in lignes]


def enregistrer_offre(
    session: Session,
    *,
    vue_le: datetime,
    source: str | None = None,
    entreprise: str = "",
    titre: str = "",
    ville: str = "",
    url: str | None = None,
    texte: str | None = None,
    texte_partiel: bool = False,
    collectes: ChampsCollectes = INCONNUS,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
    champs_requis: tuple[str, ...] = ("entreprise", "titre"),
    cle_ats: str | None = None,
    mentions: tuple[Mention, ...] = (),
    publiee_le: date | None = None,
    salaire_affiche: str | None = None,
) -> Result:
    """Rattache une Offre vue à son Offre canonique, qu'elle crée si elle est inconnue.

    `vue_le` est fourni par l'appelant et doit porter un fuseau. Lève `InformationsManquantes`
    si l'Offre est inconnue et que l'un des `champs_requis` (parmi `entreprise`, `titre`, `ville`)
    est vide ; par défaut l'entreprise et le titre sont nécessaires pour créer une Offre (le lecteur
    France Travail, dont l'email ne nomme pas toujours l'entreprise, n'exige que le titre).

    Les champs `collectes` (contrat, télétravail), quand la collecte les connaît, sont posés sur
    l'Offre créée ; sur une Offre existante ils ne comblent que ce qui était inconnu (jamais
    d'écrasement).

    Si un autre worker insère la même Offre entre la lecture et l'écriture (contrainte unique
    sur `cle_ats`), la création est annulée et la déduplication rejouée une seule fois.

    `cle_ats` (`<ats>:<slug>:<id>`) remplace celle que l'URL révèle : le polling la connaît par
    l'API de l'ATS, quelle que soit la forme de l'URL de candidature.

    `texte_partiel` dit que `texte` n'est qu'un extrait d'alerte, ou une description dont la
    complétude n'est pas démontrée, que tout texte complet supplante.

    `mentions`, `salaire_affiche` (lecture des alertes) et `publiee_le` (la date de publication
    que la Source annonce, approximative pour Indeed) sont gardés sur l'Apparition.
    """
    if vue_le.tzinfo is None:
        raise ValueError("vue_le doit porter un fuseau horaire")
    url = url_sans_identifiant_de_compte(url) if url else None
    reference = analyser_url(url) if url else None
    entrante = OffreEntrante(
        entreprise=entreprise,
        titre=titre,
        ville=ville,
        vue_le=vue_le,
        cle_ats=cle_ats or (reference.cle_ats if reference else None),
        cle_source=reference.cle_source if reference else None,
        url=normaliser_url(url) if url else None,
    )
    source = source or (reference.source if reference else SOURCE_MANUELLE)
    enregistrer = partial(
        _enregistrer,
        session,
        entrante,
        source,
        url,
        texte,
        texte_partiel,
        collectes,
        fenetre,
        champs_requis,
        mentions,
        publiee_le,
        salaire_affiche,
    )
    try:
        return enregistrer()
    except IntegrityError:
        return enregistrer()


def _enregistrer(
    session: Session,
    entrante: OffreEntrante,
    source: str,
    url: str | None,
    texte: str | None,
    texte_partiel: bool,
    collectes: ChampsCollectes,
    fenetre: timedelta,
    champs_requis: tuple[str, ...],
    mentions: tuple[Mention, ...],
    publiee_le: date | None,
    salaire_affiche: str | None,
) -> Result:
    correspondance = dedupliquer(
        entrante,
        _offres_connues(session, entrante, fenetre),
        fenetre=fenetre,
        alias=_alias(session),
    )
    with session.begin_nested():  # un conflit n'annule que cette écriture
        if correspondance is not None:
            offre = session.get(OffreCanonique, correspondance.offre_id)
            assert offre is not None
            offre.derniere_vue_le = max(en_utc(offre.derniere_vue_le), entrante.vue_le)
            if not offre.ville.strip() and entrante.ville.strip():
                # Rapprochée faute de ville : l'Offre prend la première connue, pour qu'une
                # Apparition d'une autre ville ne s'y rattache plus (#111).
                offre.ville = entrante.ville
            if offre.cle_ats is None:
                offre.cle_ats = entrante.cle_ats
            offre.completer_champs(collectes)
            creee = False
        else:
            manquants = tuple(
                nom
                for nom, valeur in (
                    ("entreprise", entrante.entreprise),
                    ("titre", entrante.titre),
                    ("ville", entrante.ville),
                )
                if nom in champs_requis and not valeur.strip()
            )
            if manquants:
                raise InformationsManquantes(manquants)
            offre = OffreCanonique(
                entreprise=entrante.entreprise,
                titre=entrante.titre,
                ville=entrante.ville,
                cle_ats=entrante.cle_ats,
                contrat=collectes.contrat,
                teletravail=collectes.teletravail,
                creee_le=entrante.vue_le,
                derniere_vue_le=entrante.vue_le,
            )
            session.add(offre)
            creee = True
        apparition = Apparition(
            offre=offre,
            source=source,
            cle_source=entrante.cle_source,
            url=url,
            url_normalisee=entrante.url,
            texte=texte,
            texte_partiel=texte_partiel,
            vue_le=entrante.vue_le,
            mentions=list(mentions),
            publiee_le=publiee_le,
            salaire_affiche=salaire_affiche,
        )
        session.add(apparition)
        session.flush()
    return Result(offre=offre, apparition=apparition, creee=creee)
