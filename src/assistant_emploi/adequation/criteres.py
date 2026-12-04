"""Critères éliminatoires : règles de code, jamais de LLM."""

import re
from dataclasses import asdict, dataclass
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.vocabulaire import ChampsCollectes, Contrat, Teletravail, libelle
from assistant_emploi.depot.fichiers import CriteresEliminatoires, NomCritereEliminatoire
from assistant_emploi.texte import sans_accents_minuscules

_ALIAS_CONTRAT = {"apprentissage": "alternance", "contrat_apprentissage": "alternance"}


REGIONS = frozenset(
    {
        "auvergne rhone alpes",
        "bourgogne franche comte",
        "bretagne",
        "centre val de loire",
        "corse",
        "grand est",
        "hauts de france",
        "ile de france",
        "normandie",
        "nouvelle aquitaine",
        "occitanie",
        "pays de la loire",
        "provence alpes cote d azur",
        "guadeloupe",
        "martinique",
        "guyane",
        "la reunion",
        "mayotte",
    }
)
"""Les régions françaises reconnues (13 métropolitaines et les DROM), sous forme normalisée."""


def _cle(texte: str) -> str:
    """Minuscules sans accents, ponctuation et tirets réduits à un espace."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sans_accents_minuscules(texte)).split())


def _normaliser_contrat(valeur: object) -> object:
    if not isinstance(valeur, str):
        return valeur
    cle = _cle(valeur).replace(" ", "_")
    return _ALIAS_CONTRAT.get(cle, cle)


class ChampsExtraits(BaseModel):
    """Les Champs de l'Offre tirés de son texte (par le LLM ou un ATS) ; `None` veut dire
    « inconnu ». Le contrat est normalisé vers le vocabulaire des Critères éliminatoires."""

    model_config = ConfigDict(frozen=True)

    contrat: Annotated[Contrat | None, BeforeValidator(_normaliser_contrat)] = None
    teletravail: Teletravail | None = None
    region: str | None = Field(default=None, description="La région française du poste.")
    experience_min_ans: float | None = Field(
        default=None,
        description="L'expérience minimale exigée, en années (le minimum d'une fourchette).",
    )
    """Le minimum d'une fourchette (« 3 à 5 ans » donne 3)."""


class ChampsOffre(ChampsExtraits):
    """Les champs d'une Offre auxquels s'appliquent les Critères éliminatoires."""

    titre: str | None = None

    def avec_connus(self, connus: ChampsCollectes) -> "ChampsOffre":
        """Ces champs, où ceux que la collecte a stockés sur l'Offre l'emportent sur ceux que le
        modèle a extraits (règle de `ChampsCollectes.completer`)."""
        stockes = connus.completer(ChampsCollectes(self.contrat, self.teletravail))
        return self.model_copy(update=asdict(stockes))

    @classmethod
    def depuis_offre_canonique(
        cls,
        offre: OffreCanonique,
        *,
        contrat: str | None = None,
        teletravail: Teletravail | None = None,
        region: str | None = None,
        experience_min_ans: float | None = None,
    ) -> "ChampsOffre":
        """Les champs que porte déjà l'Offre canonique, complétés par ceux extraits de son texte
        (les siens priment)."""
        return cls(
            titre=offre.titre,
            contrat=contrat,
            teletravail=teletravail,
            region=region,
            experience_min_ans=experience_min_ans,
        ).avec_connus(offre.champs)


@dataclass(frozen=True)
class Elimination:
    critere: NomCritereEliminatoire
    motif: str


def evaluer_criteres_eliminatoires(
    offre: ChampsOffre, criteres: CriteresEliminatoires
) -> list[Elimination]:
    """Les Critères éliminatoires que l'Offre déclenche ; un champ inconnu n'élimine jamais."""
    eliminations = []
    exclus = {_normaliser_contrat(c) for c in criteres.contrat.exclus}
    if offre.contrat is not None and offre.contrat in exclus:
        eliminations.append(Elimination("contrat", f"contrat « {offre.contrat} »"))
    motif_lieu = _motif_lieu(offre, criteres)
    if motif_lieu is not None:
        eliminations.append(Elimination("lieu", motif_lieu))
    seuil = criteres.experience.minimum_eliminatoire_ans
    if offre.experience_min_ans is not None and offre.experience_min_ans >= seuil:
        eliminations.append(Elimination("experience", f"{offre.experience_min_ans:g} ans minimum"))
    mot = _mot_exclu(offre.titre, criteres.titre.exclus)
    if mot is not None:
        eliminations.append(Elimination("titre", f"titre « {mot} »"))
    return eliminations


def _mot_exclu(titre: str | None, exclus: list[str]) -> str | None:
    """Le premier mot exclu du titre, en mot entier, sans casse ni accents."""
    if titre is None:
        return None
    titre_normalise = sans_accents_minuscules(titre)
    for mot_exclu in exclus:
        mot = sans_accents_minuscules(mot_exclu).strip()
        if mot and re.search(rf"(?<!\w){re.escape(mot)}(?!\w)", titre_normalise):
            return mot_exclu
    return None


def _motif_lieu(offre: ChampsOffre, criteres: CriteresEliminatoires) -> str | None:
    if offre.teletravail == "full_remote":
        return None if criteres.lieu.full_remote_admis else "full remote non admis"
    if offre.teletravail is None or offre.region is None:
        return None
    region = _cle(offre.region)
    # Une région non reconnue (« Paris », « IDF »…) vaut « inconnu » : elle n'élimine pas.
    if region in REGIONS and region != _cle(criteres.lieu.region):
        return f"{libelle(offre.teletravail)} hors {criteres.lieu.region}"
    return None
