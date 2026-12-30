"""Le navigateur supervisé vu de la SPA (#65) : où ouvrir Neko dans l'écran partagé du
formulaire, sur PC, à quelle extension parler dans son panneau (#125), où ranger les pages
qu'elle enregistre (#126), et l'Offre de l'onglet, à lire si son texte manque (#128) ou à
laquelle rattacher la page de l'entreprise (#152)."""

import logging
from dataclasses import dataclass
from datetime import UTC
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from procrastinate import App
from pydantic import BaseModel, Field
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.page import TAILLE_MAX
from assistant_emploi.collecte.rattachement import (
    PageDejaConnue,
    PageNonRattachable,
    derniere_offre_ouverte,
    est_rattachable,
    offre_de_la_page,
    rattacher_la_page,
)
from assistant_emploi.collecte.texte_onglet import (
    PageSansDescription,
    apparition_de_l_onglet,
    poser_le_texte_de_l_onglet,
    texte_complet_manquant,
    url_de_l_ats,
)
from assistant_emploi.db import get_session
from assistant_emploi.horloge import Horloge
from assistant_emploi.navigateur.instantane import DossierPublic, ranger_les_cadres
from assistant_emploi.navigateur.port import CadreEnregistre
from assistant_emploi.suivi.tri import reevaluable
from assistant_emploi.web.candidatures import get_horloge
from assistant_emploi.web.offres import get_job_queue, mettre_en_file_adequation_sans_echec

logger = logging.getLogger(__name__)

router = APIRouter()


class NavigateurSupervise(BaseModel):
    url: str | None
    """L'interface de Neko (`NEKO_URL`), à ouvrir dans une iframe ; absente sans Neko."""
    origines_extension: list[str]
    """Les origines de l'extension (`ORIGINES_EXTENSION`) : la SPA, dans le panneau latéral, ne
    parle qu'à elles."""


@router.get("/navigateur")
async def navigateur_supervise(request: Request) -> NavigateurSupervise:
    etat = request.app.state
    return NavigateurSupervise(url=etat.neko_url, origines_extension=etat.origines_extension)


class PageAEnregistrer(BaseModel):
    cadres: list[CadreEnregistre] = Field(min_length=1)
    """Le DOM de chaque cadre lu par l'extension, le principal d'abord."""


class PageEnregistree(BaseModel):
    instantane: str
    """Le nom du dossier de l'instantané, dans le volume privé `instantanes`."""


@router.post("/navigateur/instantanes", status_code=201)
def enregistrer_cette_page(
    body: PageAEnregistrer, request: Request, horloge: Annotated[Horloge, Depends(get_horloge)]
) -> PageEnregistree:
    """« Enregistrer cette page » depuis l'extension (#126) : range les cadres dans le dossier privé
    des instantanés, comme la commande du `pilote` (#95)."""
    vers = request.app.state.settings.instantanes_dir
    try:
        dossier = ranger_les_cadres(body.cadres, vers, moment=horloge.maintenant())
    except DossierPublic as refus:
        raise HTTPException(503, str(refus)) from refus
    except OSError as erreur:
        logger.exception("instantané non enregistré dans %s", vers)
        raise HTTPException(503, "Le dossier des instantanés est inaccessible.") from erreur
    return PageEnregistree(instantane=dossier.name)


class OngletAffiche(BaseModel):
    url: str
    """L'adresse de l'onglet affiché : ni gardée, ni journalisée (d'où le POST, sans adresse dans
    l'URL de la requête)."""


class OffreALire(BaseModel):
    offre_id: int
    entreprise: str
    titre: str
    url_ats: str | None
    """Sur une page LinkedIn, l'Offre chez son ATS, si on la connaît : à lire de préférence."""


@router.post("/navigateur/offre")
def offre_de_l_onglet(
    body: OngletAffiche, session: Annotated[Session, Depends(get_session)]
) -> OffreALire | None:
    """L'Offre dont l'onglet affiche la page, si son texte complet manque ; vide sinon."""
    apparition = apparition_de_l_onglet(session, body.url)
    if apparition is None or not texte_complet_manquant(apparition.offre):
        return None
    offre = apparition.offre
    return OffreALire(
        offre_id=offre.id,
        entreprise=offre.entreprise,
        titre=offre.titre,
        url_ats=url_de_l_ats(offre, body.url),
    )


class PageDeLOffre(BaseModel):
    """Ce que l'extension a prélevé dans la page affichée (`navigateur/offre_dom.js`)."""

    url: str
    json_ld: list[Annotated[str, Field(max_length=TAILLE_MAX)]] = Field(max_length=50)
    """Les blocs JSON-LD qui parlent d'un `JobPosting`, tels quels."""
    description: str | None = Field(max_length=TAILLE_MAX)
    """Le HTML du bloc de description, s'il y en a un."""


class TextePose(BaseModel):
    offre_id: int
    adequation_relancee: bool
    """Faux pour une Offre que l'on ne réévalue pas (décidée, en Candidature, golden set), ou si la
    file est indisponible."""


@router.post("/navigateur/offre/texte")
async def lire_cette_offre(
    body: PageDeLOffre,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> TextePose:
    """« Lire cette Offre » (#128) : pose le texte lu sur l'Apparition de la page, puis met en file
    l'Adéquation (une nouvelle si l'Offre en a déjà une)."""
    return await _relancer(job_queue, await run_in_threadpool(_poser, body, session, horloge))


@dataclass(frozen=True)
class _Pose:
    offre_id: int
    a_evaluer: bool
    deja_evaluee: bool


async def _relancer(job_queue: App, pose: _Pose) -> TextePose:
    relancee = pose.a_evaluer and await mettre_en_file_adequation_sans_echec(
        job_queue, pose.offre_id, reevaluer=pose.deja_evaluee
    )
    return TextePose(offre_id=pose.offre_id, adequation_relancee=relancee)


def _pose_a_faire(session: Session, offre_id: int) -> _Pose:
    """Ce que la pose d'un texte sur cette Offre entraînera, lu avant elle."""
    a_evaluer, deja_evaluee = session.execute(
        select(reevaluable(), exists().where(Adequation.offre_id == OffreCanonique.id)).where(
            OffreCanonique.id == offre_id
        )
    ).one()
    return _Pose(offre_id, a_evaluer, deja_evaluee)


def _poser(body: PageDeLOffre, session: Session, horloge: Horloge) -> _Pose:
    apparition = apparition_de_l_onglet(session, body.url)
    if apparition is None:
        raise HTTPException(404, "Cette page n'est celle d'aucune Offre connue.")
    if not texte_complet_manquant(apparition.offre):
        raise HTTPException(409, "Cette Offre a déjà son texte complet.")
    pose = _pose_a_faire(session, apparition.offre_id)
    try:
        poser_le_texte_de_l_onglet(
            apparition,
            json_ld=body.json_ld,
            description=body.description,
            quand=horloge.maintenant().astimezone(UTC) if pose.a_evaluer else None,
        )
    except PageSansDescription as refus:
        raise HTTPException(422, str(refus)) from refus
    session.commit()
    return pose


@router.post("/offres/{offre_id}/ouverture", status_code=204)
def offre_ouverte(
    offre_id: int,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> None:
    """L'utilisateur ouvre la page de l'Offre depuis l'app : c'est à elle que le panneau proposera
    de rattacher la page de l'entreprise (#152). Retenu par l'app et non par la SPA : celle du
    panneau et celle d'un onglet ne partagent aucun stockage."""
    offre = session.get(OffreCanonique, offre_id)
    if offre is None:
        raise HTTPException(404, "Offre inconnue")
    offre.ouverte_le = horloge.maintenant().astimezone(UTC)
    session.commit()


class OffreDeLaPage(BaseModel):
    offre_id: int
    entreprise: str
    titre: str


def _offre_de_la_page(offre: OffreCanonique) -> OffreDeLaPage:
    return OffreDeLaPage(offre_id=offre.id, entreprise=offre.entreprise, titre=offre.titre)


class OffreARattacher(OffreDeLaPage):
    """La dernière Offre ouverte dans l'app, à laquelle rattacher la page affichée. Rien de son
    Adéquation : elle peut être à l'aveugle."""

    deja_celle_de: OffreDeLaPage | None
    """L'autre Offre dont c'est déjà la page : le rattachement serait refusé."""


@router.post("/navigateur/offre/a-rattacher")
def offre_a_rattacher(
    body: OngletAffiche,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> OffreARattacher | None:
    """L'Offre à laquelle rattacher la page de l'onglet ; vide sans Offre ouverte récemment, si la
    page est déjà la sienne, ou sur une Source refusée."""
    if not est_rattachable(body.url):
        return None
    offre = derniere_offre_ouverte(session, horloge.maintenant())
    connue = offre_de_la_page(session, body.url)
    if offre is None or offre is connue:
        return None
    return OffreARattacher(
        **_offre_de_la_page(offre).model_dump(),
        deja_celle_de=_offre_de_la_page(connue) if connue else None,
    )


class PageARattacher(BaseModel):
    offre_id: int
    """L'Offre que le panneau a montrée à l'utilisateur, qui l'a confirmée."""
    page: PageDeLOffre


class RattachementRefuse(BaseModel):
    detail: str
    deja_celle_de: OffreDeLaPage | None
    """L'autre Offre dont c'est la page ; vide si c'est déjà celle de l'Offre demandée."""


@router.post(
    "/navigateur/offre/rattachement",
    response_model=TextePose,
    responses={409: {"model": RattachementRefuse}},
)
async def rattacher_cette_page(
    body: PageARattacher,
    session: Annotated[Session, Depends(get_session)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> TextePose | JSONResponse:
    """« Rattacher cette page » (#152) : ajoute à l'Offre l'Apparition de la page lue et son texte,
    puis met en file l'Adéquation d'une Offre `reevaluable`."""
    try:
        pose = await run_in_threadpool(_rattacher, body, session, horloge)
    except PageDejaConnue as refus:
        return _deja_connue(refus.offre, body.offre_id)
    return await _relancer(job_queue, pose)


def _deja_connue(connue: OffreCanonique, demandee: int) -> JSONResponse:
    refus = (
        RattachementRefuse(detail="Cette page est déjà celle de cette Offre.", deja_celle_de=None)
        if connue.id == demandee
        else RattachementRefuse(
            detail="Cette page est déjà celle d'une autre Offre.",
            deja_celle_de=_offre_de_la_page(connue),
        )
    )
    return JSONResponse(refus.model_dump(), status_code=409)


def _rattacher(body: PageARattacher, session: Session, horloge: Horloge) -> _Pose:
    offre = session.get(OffreCanonique, body.offre_id)
    if offre is None:
        raise HTTPException(404, "Offre inconnue")
    pose = _pose_a_faire(session, offre.id)
    maintenant = horloge.maintenant().astimezone(UTC)
    try:
        rattacher_la_page(
            session,
            offre,
            body.page.url,
            json_ld=body.page.json_ld,
            description=body.page.description,
            vue_le=maintenant,
            quand=maintenant if pose.a_evaluer else None,
        )
    except (PageNonRattachable, PageSansDescription) as refus:
        raise HTTPException(422, str(refus)) from refus
    session.commit()
    return pose
