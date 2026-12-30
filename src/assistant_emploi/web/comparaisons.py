"""API du mode Comparaison de l'onglet Labels (#71). Avant le choix, rien ici ne dit quelle version
de l'assistant a rédigé A ou B : ni son nom, ni son modèle, ni le nom de sa série."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.fichiers import VersionComparee
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.choix import (
    ChoixDejaFait,
    ComparaisonInconnue,
    Geste,
    choisir,
    prochaine_comparaison,
    rapports,
    series_en_cours,
)
from assistant_emploi.evaluation.models import Comparaison
from assistant_emploi.horloge import Horloge
from assistant_emploi.redaction.latex import texte_brut
from assistant_emploi.web.candidatures import get_depot, get_horloge
from assistant_emploi.web.erreurs_depot import ERREURS_DU_DEPOT, erreur_http

router = APIRouter()


class RedactionAnonyme(BaseModel):
    """Une des deux rédactions, en texte lisible, sans rien de sa version."""

    motivation: str
    accroche: str


class ComparaisonAnonyme(BaseModel):
    id: int
    entreprise: str
    intitule: str
    lieu: str
    texte: str
    a: RedactionAnonyme
    b: RedactionAnonyme


class VersionAffichee(BaseModel):
    prompt: str
    modele: str
    effort: str


class VersionDevoilee(VersionAffichee):
    role: Literal["ancienne", "nouvelle"]


class Devoilement(BaseModel):
    """Les versions de A et de B, une fois le choix fait."""

    a: VersionDevoilee
    b: VersionDevoilee


class RapportAffiche(BaseModel):
    serie: str
    ancienne: VersionAffichee
    nouvelle: VersionAffichee
    gagnees: int
    nulles: int
    perdues: int
    manquantes: int
    """Les Comparaisons prévues sans choix lisible : rédaction en échec, série interrompue…"""
    remplace: bool | None
    """La nouvelle version gagne ou fait jeu égal sur au moins 50 % des Comparaisons ; vide si les
    manquantes empêchent de trancher."""


class Comparaisons(BaseModel):
    courante: ComparaisonAnonyme | None
    faites: int
    """Les Comparaisons déjà jugées de la série en cours."""
    total: int
    rapports: list[RapportAffiche]
    """Un rapport par série terminée, la plus récente en tête."""
    illisibles: list[str]
    """Les fichiers de Comparaisons illisibles, ignorés, à corriger dans le Dépôt emploi."""


class Choix(BaseModel):
    choix: Geste


def _par_place(comparaison: Comparaison) -> dict[str, tuple[str, VersionComparee]]:
    """Le rôle et la version montrés en A et en B."""
    nouvelle = ("nouvelle", VersionComparee.model_validate(comparaison.nouvelle))
    ancienne = ("ancienne", VersionComparee.model_validate(comparaison.ancienne))
    if comparaison.nouvelle_en == "a":
        return {"a": nouvelle, "b": ancienne}
    return {"a": ancienne, "b": nouvelle}


def _anonyme(comparaison: Comparaison) -> ComparaisonAnonyme:
    redactions = {
        place: RedactionAnonyme(
            motivation=texte_brut(version.motivation), accroche=texte_brut(version.accroche)
        )
        for place, (_, version) in _par_place(comparaison).items()
    }
    return ComparaisonAnonyme(
        id=comparaison.id,
        entreprise=comparaison.entreprise,
        intitule=comparaison.intitule,
        lieu=comparaison.lieu,
        texte=comparaison.texte,
        **redactions,
    )


def _affichee(version: VersionComparee) -> VersionAffichee:
    return VersionAffichee(prompt=version.prompt, modele=version.modele, effort=version.effort)


@router.get("/labels/comparaisons")
def comparaisons(
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
) -> Comparaisons:
    attente = prochaine_comparaison(session)
    lus = depot.choix_de_comparaison()
    return Comparaisons(
        courante=_anonyme(attente.courante) if attente else None,
        faites=attente.faites if attente else 0,
        total=attente.total if attente else 0,
        rapports=[
            RapportAffiche(
                serie=r.serie,
                ancienne=_affichee(r.ancienne),
                nouvelle=_affichee(r.nouvelle),
                gagnees=r.gagnees,
                nulles=r.nulles,
                perdues=r.perdues,
                manquantes=r.manquantes,
                remplace=r.remplace,
            )
            for r in rapports(lus.choix, series_en_cours(session))
        ],
        illisibles=lus.illisibles,
    )


@router.post("/labels/comparaisons/{comparaison_id}")
def comparer(
    comparaison_id: int,
    choix: Choix,
    session: Annotated[Session, Depends(get_session)],
    depot: Annotated[Depot, Depends(get_depot)],
    horloge: Annotated[Horloge, Depends(get_horloge)],
) -> Devoilement:
    """Écrit le choix dans le Dépôt emploi, puis dévoile les deux versions."""
    try:
        comparaison = choisir(session, depot, comparaison_id, choix.choix, horloge)
    except ComparaisonInconnue as erreur:
        raise HTTPException(404, "Comparaison inconnue") from erreur
    except ChoixDejaFait as erreur:
        raise HTTPException(409, "Cette Comparaison a déjà ton choix") from erreur
    except ERREURS_DU_DEPOT as erreur:
        raise erreur_http(erreur) from erreur
    versions = {
        place: VersionDevoilee(role=role, **_affichee(version).model_dump())
        for place, (role, version) in _par_place(comparaison).items()
    }
    session.commit()
    return Devoilement(**versions)
