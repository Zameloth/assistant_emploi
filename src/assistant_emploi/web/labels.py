"""API de l'onglet Labels : la labellisation à l'aveugle du golden set et le mode cohérence.

Rien ici ne lit ni n'expose une Adéquation : ni score, ni Verdict, ni citations. La vue des
pièges (#108) ne montre pas non plus le Label : le mode cohérence re-présente ces Offres à
l'aveugle.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from procrastinate import App
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.fichiers import OffreLabellisee, Piege
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.alerte_aveugle import attend_son_entreprise_cible
from assistant_emploi.evaluation.coherence import (
    accord_de_coherence,
    offres_de_coherence,
    relabelliser,
)
from assistant_emploi.evaluation.golden_set import (
    LabelDejaDonne,
    OffreALabelliser,
    OffreSansTexte,
    SortieRefusee,
    devoiler,
    labelliser,
    offres_a_labelliser,
    sortir_du_golden_set,
    stratification,
)
from assistant_emploi.evaluation.models import MotifNoGo, OffreGolden, ValeurLabel
from assistant_emploi.evaluation.reperage_pieges import reperer_pieges
from assistant_emploi.horloge import Horloge
from assistant_emploi.suivi.candidatures import OffreInconnue
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import ERREURS_DU_DEPOT, erreur_http
from assistant_emploi.web.offres import get_job_queue, mettre_en_file_adequation_sans_echec

router = APIRouter()


class OffreSansAvis(BaseModel):
    """Une Offre à labelliser : ce que l'utilisateur lit pour se faire son avis, et rien de l'avis
    de l'assistant."""

    id: int
    entreprise: str
    titre: str
    ville: str
    url: str | None
    texte: str | None
    texte_partiel: bool
    """Le texte n'est qu'un extrait d'alerte, à compléter en lisant la page de l'Offre."""
    a_l_aveugle: bool
    """Offre d'alerte ou de tirage sans son Label. Sans aucun texte, son Label est refusé : elle se
    lit d'abord. Sans texte complet, elle peut aussi sortir du golden set
    (`POST /labels/{id}/texte-indisponible`)."""


class StratificationAffichee(BaseModel):
    go: int
    no_go: int
    eliminees: int
    no_go_total: int
    avec_pieges: int
    pieges_manquants: list[Piege]
    cible_go: int
    cible_no_go: int
    cible_eliminees: int
    atteinte: bool


class PileDeLabels(BaseModel):
    pile: list[OffreSansAvis]
    stratification: StratificationAffichee
    illisibles: list[str]
    """Les fichiers du golden set qu'une édition à la main a rendus illisibles : ignorés, à
    corriger dans le Dépôt emploi."""


class AccordAffiche(BaseModel):
    total: int
    identiques: int
    taux: float | None


class Coherence(BaseModel):
    offres: list[OffreSansAvis]
    accord: AccordAffiche


class LabelDonne(BaseModel):
    """Un go, ou un no-go avec son motif facultatif : un Critère éliminatoire, ou « autre »
    avec une note (une note seule vaut « autre »)."""

    valeur: ValeurLabel
    motif: MotifNoGo | None = None
    note: str | None = None


class LabelDeCoherence(BaseModel):
    valeur: ValeurLabel


class IndiceDePiege(BaseModel):
    piege: Piege
    extrait: str
    """Le passage du texte qui fait de l'Offre une candidate à ce piège."""


class OffreAPieges(BaseModel):
    """Une Offre labellisée, vue pour ses pièges : son texte, ses pièges marqués et les
    candidates repérées par les règles, sans son Label ni l'avis de l'assistant."""

    id: str
    entreprise: str
    intitule: str
    lieu: str
    texte: str
    pieges: list[Piege]
    indices: list[IndiceDePiege]


class PiegesDuGoldenSet(BaseModel):
    offres: list[OffreAPieges]


class PiegesCoches(BaseModel):
    """Les pièges cochés d'une Offre labellisée : ils remplacent ceux de son fichier."""

    pieges: list[Piege]


def _a_pieges(offre: OffreLabellisee) -> OffreAPieges:
    indices = reperer_pieges(f"{offre.intitule}\n{offre.texte}", offre.lieu)
    return OffreAPieges(
        id=offre.id,
        entreprise=offre.entreprise,
        intitule=offre.intitule,
        lieu=offre.lieu,
        texte=offre.texte,
        pieges=offre.pieges,
        indices=[IndiceDePiege(piege=p, extrait=e) for p, e in indices.items()],
    )


def _sans_avis(offre: OffreALabelliser) -> OffreSansAvis:
    return OffreSansAvis(
        id=offre.offre_id,
        entreprise=offre.entreprise,
        titre=offre.titre,
        ville=offre.ville,
        url=offre.url,
        texte=offre.texte,
        texte_partiel=offre.texte_partiel,
        a_l_aveugle=offre.a_l_aveugle,
    )


@router.get("/labels")
def pile_de_labels(
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> PileDeLabels:
    golden = depot.golden_set()  # une seule lecture du Dépôt par requête
    rapport = stratification(golden.offres)
    return PileDeLabels(
        pile=[_sans_avis(o) for o in offres_a_labelliser(session, golden)],
        stratification=StratificationAffichee(
            go=rapport.go,
            no_go=rapport.no_go,
            eliminees=rapport.eliminees,
            no_go_total=rapport.no_go_total,
            avec_pieges=rapport.avec_pieges,
            pieges_manquants=list(rapport.pieges_manquants),
            cible_go=rapport.cible_go,
            cible_no_go=rapport.cible_no_go,
            cible_eliminees=rapport.cible_eliminees,
            atteinte=rapport.atteinte,
        ),
        illisibles=golden.illisibles,
    )


@router.post("/labels/{offre_id}", status_code=204)
async def donner_un_label(
    offre_id: int,
    label: LabelDonne,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> Response:
    """Écrit le Label du golden set. Pour une Offre d'alerte, c'est le dévoilement : son
    Adéquation est remise en file (idempotent), ce qui retente l'ajout de son Entreprise cible,
    différé tant qu'elle était à l'aveugle."""
    try:
        d_alerte, deja_donne = await run_in_threadpool(
            _ecrire_le_label, offre_id, label, session, depot, horloge
        )
    except OffreInconnue as erreur:
        raise HTTPException(404, "Offre inconnue") from erreur
    except OffreSansTexte as erreur:
        # Pas un 409 : le Tri y lit « déjà son Label » et dévoile l'Offre.
        raise HTTPException(
            422, "Cette Offre n'a aucun texte : à lire avant de donner son Label"
        ) from erreur
    except ValueError as erreur:
        raise HTTPException(422, str(erreur)) from erreur
    if d_alerte:  # aussi au 409 : le dévoilement de rattrapage ajoute l'Entreprise cible
        await mettre_en_file_adequation_sans_echec(job_queue, offre_id)
    if deja_donne:
        raise HTTPException(409, "Cette Offre a déjà son Label")
    return Response(status_code=204)


def _ecrire_le_label(
    offre_id: int,
    label: LabelDonne,
    session: Session,
    depot: Depot,
    horloge: Horloge,
) -> tuple[bool, bool]:
    """(Offre d'alerte, Label déjà donné)."""
    golden = session.get(OffreGolden, offre_id)
    d_alerte = golden is not None and attend_son_entreprise_cible(golden.origine)
    try:
        labelliser(
            session, depot, offre_id, label.valeur, horloge, motif=label.motif, note=label.note
        )
    except LabelDejaDonne:
        # Le fichier existe : si l'écriture précédente n'a pas pu noter le dévoilement, il l'est.
        devoiler(session, offre_id, horloge)
        session.commit()
        return d_alerte, True
    session.commit()  # le dévoilement d'une Offre d'alerte à l'aveugle
    return d_alerte, False


@router.post("/labels/{offre_id}/texte-indisponible", status_code=204)
async def texte_indisponible(
    offre_id: int,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
    job_queue: Annotated[App, Depends(get_job_queue)],
) -> Response:
    """« Texte indisponible » : l'Offre à l'aveugle sans texte complet sort du golden set, sans
    Label. Comme après un Label, l'Adéquation d'une Offre d'alerte est remise en file pour
    son Entreprise cible ; et si son fichier de Label existe déjà, le refus la dévoile."""
    try:
        d_alerte, deja_labellisee = await run_in_threadpool(
            _sortir, offre_id, session, depot, horloge
        )
    except OffreInconnue as erreur:
        raise HTTPException(404, "Offre inconnue, ou hors du golden set à l'aveugle") from erreur
    except SortieRefusee as erreur:
        raise HTTPException(409, str(erreur)) from erreur
    if d_alerte:
        await mettre_en_file_adequation_sans_echec(job_queue, offre_id)
    if deja_labellisee:
        raise HTTPException(409, "Cette Offre a déjà son Label")
    return Response(status_code=204)


def _sortir(offre_id: int, session: Session, depot: Depot, horloge: Horloge) -> tuple[bool, bool]:
    """(Offre d'alerte, Label déjà donné)."""
    try:
        origine = sortir_du_golden_set(session, depot, offre_id, horloge)
        deja_labellisee = False
    except LabelDejaDonne:
        origine = session.get_one(OffreGolden, offre_id).origine
        devoiler(session, offre_id, horloge)  # la base a pu manquer ce dévoilement
        deja_labellisee = True
    session.commit()
    return attend_son_entreprise_cible(origine), deja_labellisee


@router.get("/labels/coherence")
def coherence(
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Coherence:
    golden = depot.golden_set()
    accord = accord_de_coherence(session, golden)
    return Coherence(
        offres=[_sans_avis(o) for o in offres_de_coherence(session, golden, horloge)],
        accord=AccordAffiche(total=accord.total, identiques=accord.identiques, taux=accord.taux),
    )


@router.post("/labels/coherence/{offre_id}", status_code=204)
def donner_un_label_de_coherence(
    offre_id: int,
    label: LabelDeCoherence,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Response:
    try:
        relabelliser(session, depot.golden_set(), offre_id, label.valeur, horloge)
        session.commit()
    except OffreInconnue as erreur:
        session.rollback()
        raise HTTPException(404, "Offre inconnue") from erreur
    except (LabelDejaDonne, IntegrityError) as erreur:
        session.rollback()
        raise HTTPException(409, "Cette Offre a déjà son Label de cohérence") from erreur
    return Response(status_code=204)


@router.get("/labels/pieges")
def pieges_du_golden_set(depot: Annotated[Depot, Depends(get_depot)]) -> PiegesDuGoldenSet:
    """Les Offres labellisées du golden set, pour y cocher les pièges du Protocole."""
    return PiegesDuGoldenSet(offres=[_a_pieges(o) for o in depot.golden_set().offres])


@router.put("/labels/pieges/{id_golden}", status_code=204)
def marquer_les_pieges(
    id_golden: str,
    coches: PiegesCoches,
    depot: Annotated[Depot, Depends(get_depot)],
) -> Response:
    """Remplace les pièges de l'Offre labellisée dans son fichier du golden set, par le service
    Dépôt ; son Label n'y change pas."""
    golden = depot.golden_set()
    if id_golden in golden.illisibles:
        raise HTTPException(409, "Fichier du golden set illisible, à corriger dans le Dépôt")
    if id_golden not in {o.id for o in golden.offres}:
        raise HTTPException(404, "Offre absente du golden set")
    try:
        depot.marquer_pieges(id_golden, coches.pieges)
    except ERREURS_DU_DEPOT as erreur:
        raise erreur_http(erreur) from erreur
    return Response(status_code=204)
