"""Enregistrement d'une Offre vue : déduplication, puis Offre canonique ou Apparition."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.dedup import (
    FENETRE_PAR_DEFAUT,
    Candidat,
    Confirmeur,
    OffreConnue,
    dedupliquer,
)
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.url import analyser_url


class InformationsManquantes(ValueError):
    """L'Offre est inconnue et il manque l'entreprise ou le titre pour la créer."""


@dataclass(frozen=True)
class Resultat:
    offre: OffreCanonique
    apparition: Apparition
    creee: bool


def _offres_connues(session: Session) -> list[OffreConnue]:
    return [
        OffreConnue(
            id=offre.id,
            entreprise=offre.entreprise,
            titre=offre.titre,
            ville=offre.ville,
            derniere_vue_le=_utc(offre.derniere_vue_le),
            cle_ats=offre.cle_ats,
            cles_source=frozenset(a.cle_source for a in offre.apparitions if a.cle_source),
        )
        for offre in session.scalars(select(OffreCanonique))
    ]


def _utc(moment: datetime) -> datetime:
    # SQLite rend des datetimes naïfs ; on les relit comme de l'UTC.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def enregistrer_offre(
    session: Session,
    *,
    source: str | None = None,
    entreprise: str = "",
    titre: str = "",
    ville: str = "",
    url: str | None = None,
    texte: str | None = None,
    vue_le: datetime | None = None,
    fenetre: timedelta = FENETRE_PAR_DEFAUT,
    confirmer: Confirmeur | None = None,
) -> Resultat:
    """Rattache une Offre vue à son Offre canonique, qu'elle crée si elle est inconnue.

    Lève `InformationsManquantes` si l'Offre est inconnue sans entreprise ou sans titre.
    """
    vue_le = vue_le or datetime.now(UTC)
    reference = analyser_url(url) if url else None
    source = source or (reference.source if reference else "manuel")
    cle_ats = reference.cle_ats if reference else None
    cle_source = reference.cle_source if reference else None

    correspondance = dedupliquer(
        Candidat(
            entreprise=entreprise,
            titre=titre,
            ville=ville,
            vue_le=vue_le,
            cle_ats=cle_ats,
            cle_source=cle_source,
        ),
        _offres_connues(session),
        fenetre=fenetre,
        confirmer=confirmer,
    )

    if correspondance is not None:
        offre = session.get(OffreCanonique, correspondance.offre_id)
        assert offre is not None
        offre.derniere_vue_le = max(_utc(offre.derniere_vue_le), vue_le)
        if offre.cle_ats is None:
            offre.cle_ats = cle_ats
        creee = False
    else:
        if not entreprise.strip() or not titre.strip():
            raise InformationsManquantes("entreprise et titre sont requis pour une Offre inconnue")
        offre = OffreCanonique(
            entreprise=entreprise,
            titre=titre,
            ville=ville,
            cle_ats=cle_ats,
            creee_le=vue_le,
            derniere_vue_le=vue_le,
        )
        session.add(offre)
        creee = True

    apparition = Apparition(
        offre=offre, source=source, cle_source=cle_source, url=url, texte=texte, vue_le=vue_le
    )
    session.add(apparition)
    session.flush()
    return Resultat(offre=offre, apparition=apparition, creee=creee)
