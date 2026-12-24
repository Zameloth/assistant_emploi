"""La Relecture du Dossier de candidature (#60) : ce que l'utilisateur relit avant « prête », ses
gestes sur les signalements de la Passe de vérification, et les conditions de « Marquer prête ».

« Marquer prête » exige un geste sur chaque signalement de la passe à jour des brouillons (et
sur chaque mention niée honnêtement d'un sujet de la liste « pas d'expérience »), et
la réussite de chaque vérification déterministe (#17) : le contenu n'est pas bloqué, mais chaque
signalement est regardé et les données d'évaluation sont produites.
"""

import difflib
import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field
from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.depot.brouillons import MACROS_LETTRE_JUSTIFIEES, refus_de_valeur
from assistant_emploi.depot.compilation import LIBELLES
from assistant_emploi.depot.fichiers import (
    Brouillon,
    Brouillons,
    FicheProjet,
    VarianteCvCommitee,
    ajouter_fait_nouveau,
)
from assistant_emploi.depot.port import CandidatureInconnue, Depot, Transition
from assistant_emploi.horloge import Horloge
from assistant_emploi.llm.ports import Notation, Score
from assistant_emploi.redaction.distance import scores_de_relecture
from assistant_emploi.redaction.dossier import (
    DossierLu,
    ModificationLue,
    clore_le_tour,
    empreinte_des_brouillons,
    lire_dossier,
    reecrire_variante_cv,
)
from assistant_emploi.redaction.latex import analyser_source, macros_de
from assistant_emploi.redaction.models import (
    DecisionSurProposition,
    DossierEnBase,
    Geste,
    GesteSurSignalement,
    ModificationDeContenu,
    StatutGeneration,
    TourDeRelecture,
)
from assistant_emploi.redaction.pieges_anti_ia import pieges_anti_ia
from assistant_emploi.redaction.rapport import (
    Affirmation,
    CheckStatus,
    RapportPasse,
    RapportVerification,
    StatutAffirmation,
)
from assistant_emploi.suivi.cache import inscrire
from assistant_emploi.suivi.etats import EtatCandidature

logger = logging.getLogger(__name__)


class DossierInconnu(LookupError):
    """Aucun Dossier de candidature pour cette Candidature (« Je postule » non enregistré)."""


class SignalementInconnu(LookupError):
    """Aucun signalement de cet identifiant dans la dernière Passe de vérification du Dossier."""


class RelectureTerminee(ValueError):
    """La Candidature n'est plus en préparation : son Dossier ne se relit plus."""


class PropositionInconnue(LookupError):
    """Aucune proposition de ce nom ou de cet identifiant dans le Dossier."""


class PropositionRefusee(ValueError):
    """La décision demandée sur la proposition est impossible (déjà décidée, inapplicable)."""


class TourRefuse(ValueError):
    """Le retour libre est refusé : le Dossier n'est pas (encore) prêt à relire."""


class TexteInvalide(ValueError):
    """Le texte retouché casserait le brouillon (`%` non échappé, accolades déséquilibrées…)."""


class RetoucheRefusee(ValueError):
    """La retouche est refusée : le Dossier n'est pas « prêt à relire », ou une
    régénération réécrit les brouillons."""


class PreteRefusee(ValueError):
    """« Marquer prête » est refusé : le message dit pourquoi."""


class Signalement(Affirmation):
    """Une affirmation signalée par la Passe de vérification, et le geste de l'utilisateur s'il y en
    a."""

    geste: Geste | None = None


class PdfCompiles(BaseModel):
    cv: bool
    lettre: bool

    @classmethod
    def de(cls, brouillons: Brouillons) -> "PdfCompiles":
        return cls(**{d: bool((b := brouillons.du(d)) and b.pdf) for d in ("cv", "lettre")})


class Segment(BaseModel):
    """Un morceau du diff de l'accroche : inchangé, ajouté ou retiré par rapport à la base."""

    type: Literal["egal", "ajout", "retrait"]
    texte: str


class Surcharge(BaseModel):
    """Une surcharge de la lettre (`\\accroche`, `\\valeur`, `\\conclusion`), justifiée ou non
    par l'agent : une proposition que l'utilisateur accepte ou refuse ; son acceptation la
    justifie."""

    macro: str
    valeur: str | None
    """La valeur dans la lettre ; absente une fois la surcharge refusée et retirée."""
    valeur_retiree: str | None = None
    """La valeur qu'avait la surcharge refusée, gardée pour que son acceptation la rétablisse ;
    absente si elle est dans la lettre, ou caduque (nouvelle génération, Tour de relecture)."""
    justification: str | None
    decision: DecisionSurProposition | None


class DiffAccroche(BaseModel):
    """Le diff mot à mot de `\\cvaccroche` par rapport à la Variante CV de base."""

    base: str | None
    """Le chemin de la Variante CV de base ; aucune, toute l'accroche est un ajout."""
    segments: list[Segment]


class TexteDuTour(BaseModel):
    """Le diff mot à mot d'un texte de l'agent (`motivation`, `cvaccroche`, `jobtitle`) entre
    la version précédente et les brouillons actuels."""

    macro: str
    segments: list[Segment]


class VersionPrecedente(BaseModel):
    """La version relue avant le dernier Tour de relecture, sans son PDF (#61)."""

    numero: int
    retour: str
    textes: list[TexteDuTour]


class PropositionInterdit(BaseModel):
    """L'ajout aux interdits stylistiques du `CLAUDE.md` proposé par l'agent à un Tour de
    relecture, que l'utilisateur accepte ou refuse."""

    numero: int
    """Le Tour de relecture qui l'a proposé."""
    interdit: str
    decision: DecisionSurProposition | None


class FicheChoisissable(BaseModel):
    """Une Fiche projet du Dépôt emploi où un Fait nouveau peut s'ajouter."""

    id: str
    titre: str


class PropositionFaitNouveau(BaseModel):
    """L'ajout à une Fiche projet que le geste Fait nouveau propose (#115) : le texte est
    l'affirmation signalée, la Fiche est celle de la citation du signalement ; l'utilisateur
    retouche l'un et l'autre avant de confirmer. Rien n'est écrit sans sa confirmation."""

    affirmation_id: str
    texte: str
    fiche_id: str | None
    """La Fiche projet de la citation du signalement ; aucune si elle pointe le `CLAUDE.md`,
    rien, ou une Fiche qui n'existe plus."""
    confirme: bool


class Relecture(BaseModel):
    """Ce que l'écran de Relecture présente d'un Dossier de candidature."""

    model_config = ConfigDict(frozen=True)

    dossier: str
    etat: EtatCandidature
    statut: StatutGeneration
    erreur: str | None
    """La cause d'un échec de la génération."""
    pdf: PdfCompiles
    signalements: list[Signalement]
    """Les affirmations non étayées ou interdites de la dernière passe, et les mentions niées
    honnêtement d'un sujet de la liste « pas d'expérience » (statut `negation`), en tête de
    l'écran."""
    affirmations_etayees: list[Affirmation]
    rapport: RapportVerification | None
    """Le rapport des vérifications déterministes."""
    passe_a_jour: bool
    passe_forcee: bool
    """Un Fait nouveau confirmé a changé les Fiches projet depuis la dernière Passe réussie :
    elle est à relancer (« Marquer prête » est refusée), même si les brouillons n'ont pas changé."""
    erreur_passe: str | None
    accroche: DiffAccroche | None
    """Absent tant que la Variante CV n'est pas écrite."""
    motivation: str | None
    """Le texte actuel de `\\motivation`, que l'utilisateur édite directement (#114) ; absent tant
    que la lettre n'est pas écrite."""
    cvaccroche: str | None
    """Le texte actuel de `\\cvaccroche`, qu'il édite de même."""
    modifications_de_contenu: list[ModificationLue]
    """Les modifications de fichiers de contenu du CV proposées par l'agent, à accepter ou
    refuser."""
    surcharges: list[Surcharge]
    tours: int
    """Le compteur des Tours de relecture du Dossier."""
    retour_en_cours: str | None
    """Le retour libre dont la régénération est en cours ; vide sinon."""
    erreur_tour: str | None
    """La cause de l'échec de la dernière régénération : le Dossier d'avant est resté."""
    retour_en_echec: str | None
    """Le retour de la régénération en échec, que l'écran propose de redonner."""
    empreinte: str
    """L'empreinte des brouillons actuels : elle change quand ils sont réécrits, et l'écran
    recharge alors les PDF."""
    version_precedente: VersionPrecedente | None
    """La version relue avant le dernier tour, en diff avec les brouillons ; aucune sans tour."""
    interdits_proposes: list[PropositionInterdit]
    """Les ajouts aux interdits stylistiques proposés aux Tours de relecture, décidés ou non."""
    faits_nouveaux: list[PropositionFaitNouveau]
    """Les propositions d'ajout à une Fiche projet des signalements au geste Fait nouveau,
    confirmées ou non."""
    fiches_projet: list[FicheChoisissable]
    """Les Fiches projet du Dépôt emploi, parmi lesquelles choisir celle d'un Fait nouveau."""
    pieges_anti_ia: list[str]
    """Les Pièges anti-IA du texte de l'Offre (#121), repérés par le code : le bandeau de
    l'écran les cite. Ce ne sont pas des Signalements : ni geste, ni refus de « prête »."""
    motifs_de_refus: list[str]
    """Pourquoi « Marquer prête » serait refusé ; vide, elle est possible."""

    @computed_field
    @property
    def prete_possible(self) -> bool:
        return not self.motifs_de_refus


def lire_relecture(
    session: Session,
    dossier: str,
    *,
    etat: EtatCandidature,
    brouillons: Brouillons,
    variantes_cv: list[VarianteCvCommitee],
    fiches: list[FicheProjet],
    dossiers_par_contenu: Mapping[str, list[str]] | None = None,
) -> Relecture:
    """La Relecture du Dossier, d'après la base, l'état de la Candidature et ses brouillons tels
    qu'ils sont dans le Dépôt emploi. `dossiers_par_contenu` donne les autres Dossiers en
    préparation par fichier de contenu : une modification acceptée ou annulée les nomme, son
    retour en arrière changeant aussi leur CV. Lève `DossierInconnu`."""
    lu = lire_dossier(session, dossier)
    if lu is None:
        raise DossierInconnu(dossier)
    gestes = _gestes(session, dossier)
    passe_a_jour = lu.passe_a_jour(brouillons)
    signalements = [Signalement(**a.model_dump(), geste=gestes.get(a.id)) for a in _a_regarder(lu)]
    pdf = PdfCompiles.de(brouillons)
    return Relecture(
        dossier=dossier,
        etat=etat,
        statut=lu.statut,
        erreur=lu.erreur,
        pdf=pdf,
        signalements=signalements,
        affirmations_etayees=[a for a in lu.passe.affirmations if not a.signalee]
        if lu.passe
        else [],
        rapport=lu.rapport,
        passe_a_jour=passe_a_jour,
        passe_forcee=lu.passe_forcee,
        erreur_passe=lu.erreur_passe,
        accroche=diff_accroche(brouillons.cv, variantes_cv, base=lu.variante_cv_de_base),
        motivation=macros_de(brouillons.lettre.tex).get("motivation")
        if brouillons.lettre
        else None,
        cvaccroche=macros_de(brouillons.cv.tex).get("cvaccroche") if brouillons.cv else None,
        modifications_de_contenu=[
            m.model_copy(
                update={
                    "autres_dossiers": (dossiers_par_contenu or {}).get(Path(m.fichier).stem, [])
                }
            )
            if m.statut in ("acceptee", "annulee")
            else m
            for m in lu.modifications_de_contenu
        ],
        surcharges=_surcharges(lu, brouillons.lettre),
        tours=len(lu.tours),
        retour_en_cours=lu.retour_en_cours,
        erreur_tour=lu.erreur_tour,
        retour_en_echec=lu.retour_en_echec,
        empreinte=empreinte_des_brouillons(brouillons),
        version_precedente=_version_precedente(lu, brouillons),
        interdits_proposes=[
            PropositionInterdit(
                numero=t.numero, interdit=t.interdit_propose, decision=t.decision_interdit
            )
            for t in lu.tours
            if t.interdit_propose
        ],
        faits_nouveaux=_faits_nouveaux(session, dossier, signalements, fiches),
        fiches_projet=[FicheChoisissable(id=f.id, titre=f.titre) for f in fiches],
        pieges_anti_ia=_pieges_de_l_offre(session, lu.offre_id),
        motifs_de_refus=_motifs_de_refus(lu, etat, pdf, passe_a_jour, signalements),
    )


def _pieges_de_l_offre(session: Session, offre_id: int | None) -> list[str]:
    """Les Pièges anti-IA du texte retenu de l'Offre du Dossier, celui que la rédaction a lu."""
    offre = session.get(OffreCanonique, offre_id) if offre_id is not None else None
    texte = offre.texte_retenu if offre is not None else None
    return pieges_anti_ia(texte) if texte else []


def _faits_nouveaux(
    session: Session, dossier: str, signalements: list[Signalement], fiches: list[FicheProjet]
) -> list[PropositionFaitNouveau]:
    """Une proposition par signalement au geste Fait nouveau, et par Fait nouveau déjà commité :
    celle-ci porte le texte et la Fiche tels que l'utilisateur les a confirmés."""
    confirmes = {
        affirmation_id: (fiche_id, texte)
        for affirmation_id, fiche_id, texte in session.execute(
            select(
                GesteSurSignalement.affirmation_id,
                GesteSurSignalement.ajout_fiche_id,
                GesteSurSignalement.ajout_texte,
            ).where(
                GesteSurSignalement.dossier == dossier,
                GesteSurSignalement.ajout_confirme_le.is_not(None),
            )
        )
    }
    ids = {f.id for f in fiches}
    propositions = []
    for s in signalements:
        if s.id in confirmes:
            fiche_id, texte = confirmes[s.id]
            propositions.append(
                PropositionFaitNouveau(
                    affirmation_id=s.id, texte=texte, fiche_id=fiche_id, confirme=True
                )
            )
        elif s.geste == "fait_nouveau":
            propositions.append(
                PropositionFaitNouveau(
                    affirmation_id=s.id,
                    texte=s.affirmation,
                    fiche_id=s.fiche_id if s.fiche_id in ids else None,
                    confirme=False,
                )
            )
    return propositions


def _a_regarder(lu: DossierLu) -> list[Affirmation]:
    """Ce qui attend un geste de l'utilisateur : les signalements de la Passe, et les mentions niées
    honnêtement des vérifications déterministes (#86)."""
    return [
        *(lu.passe.signalements if lu.passe else []),
        *(lu.rapport.signalements_de_negation(lu.passe) if lu.rapport else []),
    ]


def verifier_en_preparation(depot: Depot, dossier: str) -> None:
    """La garde commune de la Relecture : lève `RelectureTerminee` si la Candidature n'est plus
    « en préparation » (les retours en arrière y ajoutent `_relecture_en_cours`). Les écritures
    du Dépôt (brouillons, fichiers de contenu, « prête ») la refont sous le verrou du Service
    Dépôt ; un geste enregistré pendant un passage à
    « prête » concurrent n'est qu'une donnée d'évaluation de plus."""
    etat = depot.suivi(dossier).etat
    if etat != "en_preparation":
        raise RelectureTerminee(f"la Candidature {dossier} n'est plus en préparation ({etat})")


def relire_dans_le_depot(session: Session, depot: Depot, dossier: str) -> Relecture:
    """La Relecture du Dossier, avec l'état et les brouillons lus dans le Dépôt emploi."""
    suivi = depot.suivi(dossier)
    contexte = depot.contexte_redaction(dossier)
    lu = lire_dossier(session, dossier)
    partages = (
        _dossiers_par_contenu(session, depot, dossier)
        if lu and any(m.statut in ("acceptee", "annulee") for m in lu.modifications_de_contenu)
        else {}
    )
    return lire_relecture(
        session,
        dossier,
        etat=suivi.etat,
        brouillons=depot.brouillons(dossier),
        variantes_cv=contexte.variantes_cv,
        fiches=contexte.fiches_projet,
        dossiers_par_contenu=partages,
    )


def marquer_prete(
    session: Session, depot: Depot, dossier: str, horloge: Horloge, *, avec_scores: bool = False
) -> list[Score]:
    """« Marquer prête » : vérifie la Relecture, puis le Dépôt copie les PDF et commite
    « Candidature X » ; le cache des Candidatures suit aussitôt. Lève `PreteRefusee` avec ses
    motifs, `DossierInconnu`, ou les erreurs d'écriture du Dépôt. L'appelant valide la
    session.

    La ligne du Dossier est verrouillée d'abord, comme pour une retouche ou un retour libre :
    aucune ne s'intercale entre la vérification de la Relecture et le commit des brouillons.

    Avec `avec_scores`, rend les scores de relecture (`distance.scores_de_relecture`), calculés
    avant que « prête » ne déplace les brouillons : l'appelant les envoie une fois la session
    validée (`envoyer_les_scores`), jamais pendant la transaction."""
    session.get(DossierEnBase, dossier, with_for_update=True)
    relecture = relire_dans_le_depot(session, depot, dossier)
    if relecture.motifs_de_refus:
        raise PreteRefusee(f"« prête » refusée : {' ; '.join(relecture.motifs_de_refus)}")
    scores = _scores_avant_prete(session, depot, dossier) if avec_scores else []
    depot.marquer_prete(dossier, horloge.aujourd_hui())
    inscrire(session, dossier, depot.suivi(dossier))
    return scores


def _scores_avant_prete(session: Session, depot: Depot, dossier: str) -> list[Score]:
    """Les scores de relecture, lus avant que « prête » ne déplace les brouillons ; aucun quand
    leur calcul échoue (journalisé) : il ne bloque pas « prête »."""
    try:
        lu = lire_dossier(session, dossier)
        return scores_de_relecture(lu, depot.brouillons(dossier)) if lu else []
    except Exception:
        logger.exception("Dossier %s : scores de relecture non calculés", dossier)
        return []


def envoyer_les_scores(notation: Notation, dossier: str, scores: list[Score]) -> None:
    """Envoie les scores de relecture à Langfuse ; son échec, journalisé, ne défait rien."""
    if not scores:
        return
    try:
        notation.noter(scores)
    except Exception:
        logger.exception("Dossier %s : scores de relecture non envoyés à Langfuse", dossier)


def _modification_verrouillee(
    session: Session, depot: Depot, dossier: str, modification_id: int
) -> ModificationDeContenu:
    """La ligne verrouillée d'une modification de ce Dossier : lève `RelectureTerminee` ou
    `PropositionInconnue`."""
    verifier_en_preparation(depot, dossier)
    ligne = session.get(ModificationDeContenu, modification_id, with_for_update=True)
    if ligne is None or ligne.dossier != dossier:
        raise PropositionInconnue(f"aucune modification {modification_id} pour {dossier}")
    return ligne


def _relecture_en_cours(session: Session, dossier: str) -> DossierLu:
    """Le Dossier en Relecture en cours (`pret_a_relire`, sans régénération) : les retours en
    arrière n'ont lieu que là. Lève `DossierInconnu`, ou `PropositionRefusee` (pas prêt à relire,
    ou régénération en cours : l'agent réécrit les brouillons)."""
    lu = lire_dossier(session, dossier)
    if lu is None:
        raise DossierInconnu(dossier)
    if lu.statut != "pret_a_relire":
        raise PropositionRefusee(f"le Dossier {dossier} n'est pas prêt à relire ({lu.statut})")
    if lu.retour_en_cours is not None:
        raise PropositionRefusee("une régénération est en cours : l'agent réécrit la lettre")
    return lu


def _dossiers_par_contenu(session: Session, depot: Depot, dossier: str) -> dict[str, list[str]]:
    """Les autres Dossiers en préparation, par fichier de contenu du CV (son nom sans extension,
    la macro `\\contentfile` de leur Variante CV) : un fichier de contenu est partagé par toutes
    les Variantes CV qui le chargent. Quel que soit l'état du Dossier (prêt à relire, en
    génération ou en régénération), dès que sa Candidature est « en préparation » et que sa
    Variante CV est écrite ; les Candidatures prêtes, envoyées ou abandonnées n'en font pas
    partie : leurs PDF sont déjà compilés. Au mieux : un Dossier dont le Dépôt ne se lit pas est
    ignoré (journalisé), il ne fait échouer ni l'écran, ni le geste."""
    par_contenu: dict[str, list[str]] = {}
    autres = session.scalars(
        select(DossierEnBase.dossier)
        .where(DossierEnBase.dossier != dossier)
        .order_by(DossierEnBase.dossier)
    )
    for autre in autres:
        try:
            if depot.suivi(autre).etat != "en_preparation":
                continue
            cv = depot.brouillons(autre).cv
        except CandidatureInconnue:
            continue
        except Exception:
            logger.warning("Dossier %s : Dépôt illisible, contenu partagé ignoré", autre)
            continue
        contenu = macros_de(cv.tex).get("contentfile") if cv else None
        if contenu:
            par_contenu.setdefault(Path(contenu).stem, []).append(autre)
    return par_contenu


def _autres_dossiers(session: Session, depot: Depot, dossier: str, fichier: str) -> list[str]:
    return _dossiers_par_contenu(session, depot, dossier).get(Path(fichier).stem, [])


def _forcer_les_passes(session: Session, dossiers: list[str]) -> None:
    """Le contenu du CV a changé sous leurs brouillons : l'empreinte de la Passe de vérification
    ne le couvre pas, la prochaine Passe de chacun de ces Dossiers est forcée (`version_fiches`,
    comme un Fait nouveau, #115) et « Marquer prête » refusée tant qu'elle n'a pas tourné. Un
    Dossier en génération ou en régénération la lit à la fin de sa rédaction."""
    for dossier in dossiers:
        ligne = session.get(DossierEnBase, dossier, with_for_update=True)
        if ligne is not None:
            ligne.version_fiches += 1


def decider_modification(
    session: Session,
    depot: Depot,
    dossier: str,
    modification_id: int,
    decision: DecisionSurProposition,
) -> list[str]:
    """Accepte ou refuse une modification de fichier de contenu proposée : une fois, ou, après
    une annulation (`annuler_modification`), l'accepter de nouveau (jamais la refuser). Acceptée
    pour la première fois, le Dépôt l'écrit dans le fichier de contenu, en un commit dont la base
    garde le SHA ; ré-acceptée, il défait le commit d'annulation (fusion à trois voies). Le Dépôt
    écrit avant la base : si la base échoue ensuite, la modification reste proposée, et
    l'accepter de nouveau la marque acceptée (le Dépôt ne réécrit pas une modification déjà
    appliquée ; son commit n'est alors plus connu, et elle ne s'annulera plus).

    Rend les autres Dossiers en préparation qui chargent le même fichier de contenu, lus avant
    l'écriture : leur CV change aussi. La Passe de chacun d'eux, et celle du Dossier, est forcée
    (voir `_forcer_les_passes`) ; l'appelant met en file leur vérification (les brouillons sont à
    recompiler et revérifier). Lève `RelectureTerminee`, `PropositionInconnue`,
    `PropositionRefusee` (déjà décidée, sans diff, refus d'une modification annulée, ou
    ré-acceptation hors Relecture en cours ou sans commit d'annulation connu), ou les erreurs
    d'écriture du Dépôt. L'appelant valide la session."""
    ligne = _modification_verrouillee(session, depot, dossier, modification_id)
    autres: list[str] = []
    if ligne.statut == "annulee":
        _relecture_en_cours(session, dossier)
        if decision == "refusee":
            raise PropositionRefusee(f"la modification {modification_id} est annulée")
        if ligne.commit_du_depot is None:
            raise PropositionRefusee(
                f"le commit de l'annulation de la modification {modification_id} n'est pas gardé "
                ": elle ne peut plus être acceptée de nouveau"
            )
        autres = _autres_dossiers(session, depot, dossier, ligne.fichier)
        ligne.commit_du_depot = depot.inverser_modification_de_contenu(
            dossier, fichier=ligne.fichier, commit=ligne.commit_du_depot
        )
    elif ligne.statut != "proposee":
        raise PropositionRefusee(f"la modification {modification_id} est déjà {ligne.statut}")
    elif decision == "acceptee":
        if ligne.diff is None:
            raise PropositionRefusee(
                f"le passage à remplacer ne figure pas dans {ligne.fichier} : rien à appliquer"
            )
        autres = _autres_dossiers(session, depot, dossier, ligne.fichier)
        ligne.commit_du_depot = depot.appliquer_modification_de_contenu(
            dossier, fichier=ligne.fichier, avant=ligne.avant, apres=ligne.apres
        )
    ligne.statut = decision
    if decision == "acceptee":
        _forcer_les_passes(session, [dossier, *autres])
    return autres


def annuler_modification(
    session: Session, depot: Depot, dossier: str, modification_id: int
) -> list[str]:
    """Annule une modification de contenu acceptée, en Relecture en cours seulement : le Dépôt
    défait, en un nouveau commit, ce que le commit gardé à l'acceptation avait changé (fusion à
    trois voies : seul ce changement, là où il a été fait), et la base garde le SHA de
    l'annulation. L'historique n'est jamais réécrit. La modification passe à `annulee` ; elle
    peut être acceptée de nouveau, jusqu'au prochain Tour de relecture ou à la prochaine
    génération.

    Refusée par `EcritureRefusee` si le fichier a changé depuis à cet endroit (conflit avec une
    modification plus récente qui touche le même passage ou une ligne adjacente), et par
    `PropositionRefusee` si le commit n'est pas gardé (acceptée avant que la base le garde, ou
    reprise après une panne). Le Dépôt écrit avant la base : une annulation reprise après un
    échec de la base retrouve son commit (`Inverse: <sha>`) et ne réécrit rien.

    Rend les autres Dossiers en préparation qui chargent le même fichier de contenu, lus avant
    l'écriture, à revérifier ; leur Passe et celle du Dossier sont forcées (voir
    `decider_modification`). Lève aussi `RelectureTerminee`, `DossierInconnu`,
    `PropositionInconnue` et `PropositionRefusee` (pas acceptée, Dossier hors Relecture ou en
    régénération). L'appelant valide la session."""
    ligne = _modification_verrouillee(session, depot, dossier, modification_id)
    _relecture_en_cours(session, dossier)
    if ligne.statut != "acceptee":
        raise PropositionRefusee(
            f"la modification {modification_id} n'est pas acceptée ({ligne.statut}) : "
            "rien à annuler"
        )
    if ligne.commit_du_depot is None:
        raise PropositionRefusee(
            f"le commit de la modification {modification_id} n'est pas gardé (acceptée avant "
            "cette version, ou reprise après une panne) : elle ne peut pas être annulée"
        )
    autres = _autres_dossiers(session, depot, dossier, ligne.fichier)
    ligne.commit_du_depot = depot.inverser_modification_de_contenu(
        dossier, fichier=ligne.fichier, commit=ligne.commit_du_depot
    )
    ligne.statut = "annulee"
    _forcer_les_passes(session, [dossier, *autres])
    return autres


def decider_surcharge(
    session: Session,
    depot: Depot,
    dossier: str,
    macro: str,
    decision: DecisionSurProposition,
) -> bool:
    """Accepte ou refuse une surcharge de la lettre, justifiée ou non par l'agent. Refusée, elle
    est retirée du brouillon de la lettre, qui reprend le paragraphe du template. Acceptée sans
    justification de l'agent, le geste de l'utilisateur la justifie. Rend vrai quand les brouillons
    sont à recompiler et revérifier, ce que l'appelant met en file : un refus, un rétablissement, ou
    une acceptation que le rapport signale encore comme non justifiée. Une surcharge refusée se
    rétablit en l'acceptant : sa valeur, gardée au refus (`valeurs_surcharges_refusees`), est
    réécrite dans la lettre ; caduque après une génération ou un Tour de relecture, elle ne se
    rétablit plus. Le Dépôt écrit avant la base : un refus repris après un échec de la base ne
    retrouve plus la macro dans la lettre, sa valeur n'est pas gardée.
    Lève `RelectureTerminee`, `DossierInconnu`, `PropositionInconnue`, `PropositionRefusee`
    (Dossier hors Relecture, régénération en cours, ou surcharge retirée dont la valeur n'est pas
    gardée), ou les erreurs d'écriture du Dépôt. L'appelant valide la session."""
    verifier_en_preparation(depot, dossier)
    lu = _relecture_en_cours(session, dossier)
    lettre = depot.brouillons(dossier).lettre
    surcharge = next((s for s in _surcharges(lu, lettre) if s.macro == macro), None)
    if surcharge is None:
        raise PropositionInconnue(f"aucune surcharge de \\{macro} dans la lettre de {dossier}")
    ligne = session.get_one(DossierEnBase, dossier, with_for_update=True)
    gardees = dict(ligne.valeurs_surcharges_refusees or {})
    macros = macros_de(lettre.tex) if lettre is not None else {}
    if decision == "acceptee" and surcharge.valeur is None:
        if surcharge.valeur_retiree is None:
            raise PropositionRefusee(
                f"la surcharge de \\{macro} est retirée de la lettre de {dossier} et sa valeur "
                "n'a pas été gardée : le refus a été repris après une erreur, elle ne se "
                "rétablit pas"
            )
        depot.ecrire_lettre(dossier, macros={**macros, macro: surcharge.valeur_retiree})
        del gardees[macro]
        a_reverifier = True
    elif decision == "refusee":
        retiree = macros.pop(macro, None)
        if retiree is not None:
            depot.ecrire_lettre(dossier, macros=macros)
            gardees[macro] = retiree
        a_reverifier = True
    else:
        a_reverifier = _signalee_non_justifiee(lu, macro)
    ligne.valeurs_surcharges_refusees = gardees
    ligne.decisions_surcharges = {**(ligne.decisions_surcharges or {}), macro: decision}
    return a_reverifier


def _signalee_non_justifiee(lu: DossierLu, macro: str) -> bool:
    """Vrai si le rapport enregistré reproche à cette macro de n'être pas justifiée."""
    return lu.rapport is not None and any(
        d.code == "justification_manquante" and d.macro == macro
        for check in lu.rapport.checks
        for d in check.details
    )


def demander_un_tour(session: Session, depot: Depot, dossier: str, retour: str) -> int:
    """Enregistre le retour libre de l'utilisateur sur le Dossier : un Tour de relecture commence,
    que la régénération dans le worker (`GenerateurDossier.regenerer`) termine. Un nouveau retour
    pendant une régénération la remplace : seule la dernière demande enregistre sa version.
    Renvoie le numéro de la demande. La version relue est figée ici, au premier retour d'un
    tour (un retour qui en remplace un autre garde la sienne, comme le tour qui suit une
    version relue non remise) : c'est la version d'avant du tour, et celle qu'un échec remet,
    même si un travail interrompu a déjà réécrit les brouillons.

    Lève `RelectureTerminee` (Candidature plus en préparation, Relecture terminée),
    `DossierInconnu` ou `TourRefuse` (Dossier pas prêt à relire). L'appelant valide la session,
    puis met la régénération en file."""
    verifier_en_preparation(depot, dossier)
    ligne = session.get(DossierEnBase, dossier, with_for_update=True)
    if ligne is None:
        raise DossierInconnu(dossier)
    if ligne.statut != "pret_a_relire":
        raise TourRefuse(f"le Dossier de {dossier} n'est pas prêt à relire")
    if not retour.strip():
        raise TourRefuse("le retour est vide")
    if ligne.version_relue is None:
        ligne.version_relue = depot.brouillons(dossier).model_dump(mode="json")
    ligne.retour_en_cours = retour.strip()
    ligne.demande += 1
    ligne.reprises = 0
    ligne.erreur_tour = None
    ligne.retour_en_echec = None
    return ligne.demande


MacroRetouchable = Literal["motivation", "cvaccroche"]
"""Les textes que l'utilisateur retouche à la main dans la Relecture ; `\\jobtitle` n'est pas de
ceux-là."""

_INPUT_SEUL = re.compile(r"\\input\{[^{}]*\}")


def retoucher_un_texte(
    session: Session, depot: Depot, dossier: str, macro: MacroRetouchable, texte: str
) -> bool:
    """Retouche de `\\motivation` (lettre) ou de `\\cvaccroche` (Variante CV) par l'utilisateur,
    comme la retouche d'une Réponse : le Dépôt réécrit le brouillon, sous le verrou de la ligne du
    Dossier, que prennent aussi un retour libre et « prête » : une retouche ne se mêle donc pas
    à une régénération qui commence, et ne s'intercale pas avant « prête ». Ce n'est pas un Tour
    de relecture : ni le compteur de tours, ni le numéro de demande, ni `premier_jet` (la
    dernière version de l'agent) ne bougent. Rend vrai quand les brouillons ont changé, donc à
    recompiler et revérifier (vérifications déterministes et Passe de vérification), ce que
    l'appelant met en file ; l'échec d'une ancienne Passe n'est plus d'actualité (`erreur_passe`
    est remise à zéro). Faux si le texte est déjà le bon.

    Le texte est du source LaTeX, comme celui de l'agent : il est refusé (`TexteInvalide`) s'il
    ne se relirait pas tel quel, plutôt qu'échappé en silence. Un brouillon que la relecture des
    macros ne retrouve pas en entier n'est jamais réécrit (`RetoucheRefusee`) : il perdrait ce
    qu'elle n'a pas retrouvé.

    Lève `RelectureTerminee`, `DossierInconnu`, `RetoucheRefusee` (Dossier pas prêt à relire,
    régénération en cours, brouillon absent ou illisible), `TexteInvalide`, ou les erreurs
    d'écriture du Dépôt. L'appelant valide la session."""
    verifier_en_preparation(depot, dossier)
    ligne = session.get(DossierEnBase, dossier, with_for_update=True)
    if ligne is None:
        raise DossierInconnu(dossier)
    if ligne.statut != "pret_a_relire":
        raise RetoucheRefusee(f"le Dossier de {dossier} n'est pas prêt à relire")
    if ligne.retour_en_cours is not None:
        raise RetoucheRefusee("une régénération est en cours : l'agent réécrit les brouillons")
    texte = texte.strip()
    if not texte:
        raise TexteInvalide("le texte est vide")
    if refus := refus_de_valeur(texte):
        raise TexteInvalide(refus)
    brouillons = depot.brouillons(dossier)
    brouillon = brouillons.lettre if macro == "motivation" else brouillons.cv
    if brouillon is None or _INPUT_SEUL.fullmatch(analyser_source(brouillon.tex).reste) is None:
        raise RetoucheRefusee(
            "le brouillon ne se relit plus fidèlement : le réécrire perdrait des macros"
        )
    macros = macros_de(brouillon.tex)
    if macros.get(macro) == texte:
        return False
    if macro == "motivation":
        depot.ecrire_lettre(dossier, macros={**macros, "motivation": texte})
    else:
        reecrire_variante_cv(depot, dossier, brouillon, ligne.langue, cvaccroche=texte)
    ligne.erreur_passe = None
    return True


def annuler_le_tour(session: Session, dossier: str, demande: int, pourquoi: str) -> None:
    """Clôt le Tour de relecture de la demande `demande`, quand sa régénération n'a pas pu
    être mise en file : le Dossier n'attend pas une régénération qui ne viendra pas. Un retour
    plus récent, mis en file entre-temps, n'est pas touché. L'appelant valide la session."""
    ligne = session.get(DossierEnBase, dossier, with_for_update=True)
    if ligne is not None and ligne.demande == demande and ligne.retour_en_cours is not None:
        clore_le_tour(ligne, pourquoi)


def decider_interdit(
    session: Session,
    depot: Depot,
    dossier: str,
    numero: int,
    decision: DecisionSurProposition,
) -> None:
    """Accepte ou refuse, une seule fois, l'ajout aux interdits stylistiques proposé au Tour de
    relecture `numero`. Seule une acceptation écrit : le Dépôt l'ajoute au `CLAUDE.md`, en un
    commit, avant la base (une acceptation reprise après un échec de la base ne le réécrit
    pas). L'interdit porte sur tout le Dépôt emploi : il reste décidable après la Relecture
    (Candidature prête, envoyée ou abandonnée). Lève `PropositionInconnue`,
    `PropositionRefusee` (déjà décidée) ou les erreurs d'écriture du Dépôt. L'appelant valide
    la session."""
    tour = session.scalars(
        select(TourDeRelecture)
        .where(TourDeRelecture.dossier == dossier, TourDeRelecture.numero == numero)
        .with_for_update()
    ).one_or_none()
    if tour is None or not tour.interdit_propose:
        raise PropositionInconnue(f"aucun interdit stylistique proposé au tour {numero}")
    if tour.decision_interdit is not None:
        raise PropositionRefusee(f"l'interdit du tour {numero} est déjà {tour.decision_interdit}")
    if decision == "acceptee":
        depot.ajouter_interdit_stylistique(tour.interdit_propose)
    tour.decision_interdit = decision


def _proposition_de_fait_nouveau(
    session: Session, dossier: str, affirmation_id: str, *, verrouiller: bool = True
) -> GesteSurSignalement:
    """Le geste Fait nouveau d'un signalement : la proposition d'ajout à une Fiche projet,
    verrouillée pour la confirmer. Lève `PropositionInconnue` sans ce geste."""
    requete = select(GesteSurSignalement).where(
        GesteSurSignalement.dossier == dossier,
        GesteSurSignalement.affirmation_id == affirmation_id,
    )
    geste = session.scalars(requete.with_for_update() if verrouiller else requete).one_or_none()
    if geste is None or geste.geste != "fait_nouveau":
        raise PropositionInconnue(f"aucun Fait nouveau sur le signalement {affirmation_id}")
    return geste


def apercu_fait_nouveau(
    session: Session, depot: Depot, dossier: str, affirmation_id: str, fiche_id: str, texte: str
) -> str:
    """Le diff unifié que la confirmation ferait à la Fiche projet ; vide si le fait y figure
    déjà. Ne lit que le Dépôt, sans verrou : rien n'est écrit. Les contrôles d'écriture
    (texte vide…) restent ceux du Dépôt, à la confirmation. Lève `PropositionInconnue` (pas de
    geste Fait nouveau sur ce signalement) ou `PropositionRefusee` (Fiche inexistante)."""
    _proposition_de_fait_nouveau(session, dossier, affirmation_id, verrouiller=False)
    fiche = next((f for f in depot.fiches_projet() if f.id == fiche_id), None)
    if fiche is None:
        raise PropositionRefusee(f"aucune Fiche projet {fiche_id!r}")
    nouvelle = ajouter_fait_nouveau(fiche.texte, texte)
    chemin = f"projets/{fiche.id}.md"
    return "".join(
        difflib.unified_diff(
            fiche.texte.splitlines(keepends=True),
            (nouvelle or fiche.texte).splitlines(keepends=True),
            fromfile=chemin,
            tofile=chemin,
        )
    )


def confirmer_fait_nouveau(
    session: Session,
    depot: Depot,
    dossier: str,
    affirmation_id: str,
    fiche_id: str,
    texte: str,
    *,
    moment: datetime,
) -> None:
    """Confirme, une seule fois, la proposition de Fait nouveau d'un signalement : le Dépôt
    ajoute le texte retouché à la Fiche projet choisie, en un commit, avant la base (une
    confirmation reprise après un échec de la base ne le réécrit pas). La Passe de vérification
    du Dossier est ensuite à relancer, forcée : les Fiches projet ont changé sous des
    brouillons inchangés (`DossierEnBase.version_fiches`) ; l'appelant la met en file. La Fiche
    est celle du Dépôt, pas forcément celle de la citation. Lève `PropositionInconnue` (pas de
    geste Fait nouveau), `PropositionRefusee` (déjà confirmée, ou Tour de relecture en cours) ou
    les erreurs d'écriture du Dépôt (`EcritureRefusee` : Fiche inexistante). L'appelant valide
    la session."""
    geste = _proposition_de_fait_nouveau(session, dossier, affirmation_id)
    ligne = session.get(DossierEnBase, dossier, with_for_update=True)
    if ligne is not None and ligne.retour_en_cours is not None:
        raise PropositionRefusee("une régénération est en cours : le Dossier est réécrit")
    if geste.ajout_confirme_le is not None:
        raise PropositionRefusee(f"le Fait nouveau de {affirmation_id} est déjà confirmé")
    texte = texte.strip()
    depot.ajouter_fait_nouveau(fiche_id, texte)
    geste.ajout_fiche_id = fiche_id
    geste.ajout_texte = texte
    geste.ajout_confirme_le = moment.astimezone(UTC)
    if ligne is not None:
        ligne.version_fiches += 1


def abandonner(session: Session, depot: Depot, dossier: str, horloge: Horloge) -> None:
    """Abandonne la Candidature (Issue « abandonnée ») : avant « prête », le Dépôt supprime ses
    brouillons non commités. Le cache des Candidatures suit aussitôt. Lève les erreurs
    d'écriture du Dépôt (`EcritureRefusee` si la Candidature ne peut plus être abandonnée).
    L'appelant valide la session."""
    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=horloge.aujourd_hui()))
    inscrire(session, dossier, depot.suivi(dossier))


def variante_cv_de_base(
    cv: Brouillon | None, variantes_cv: list[VarianteCvCommitee]
) -> VarianteCvCommitee | None:
    """La Variante CV de base de l'accroche du brouillon, fixée à la génération : l'agent part
    d'un fichier de contenu, pas d'une Variante CV ; la base est donc, parmi les Variantes CV
    commitées qui ne sont d'aucune Candidature, celle qui s'appuie sur le même fichier de
    contenu (à défaut, n'importe laquelle) et dont l'accroche est la plus proche."""
    macros = macros_de(cv.tex) if cv else {}
    accroche = macros.get("cvaccroche")
    if accroche is None:
        return None
    bases = [v for v in variantes_cv if v.candidature is None and "cvaccroche" in macros_de(v.tex)]
    memes = [v for v in bases if macros_de(v.tex).get("contentfile") == macros.get("contentfile")]
    mots = accroche.split()
    return max(
        memes or bases,
        key=lambda v: difflib.SequenceMatcher(
            None, macros_de(v.tex)["cvaccroche"].split(), mots
        ).ratio(),
        default=None,
    )


def diff_accroche(
    cv: Brouillon | None, variantes_cv: list[VarianteCvCommitee], *, base: str | None
) -> DiffAccroche | None:
    """Le diff mot à mot de l'accroche du brouillon par rapport à la Variante CV de base
    enregistrée à la génération (`base`, son chemin). Repli pour un Dossier généré avant cet
    enregistrement, ou dont la base a disparu du Dépôt : `variante_cv_de_base`, calculée ici."""
    accroche = macros_de(cv.tex).get("cvaccroche") if cv else None
    if accroche is None:
        return None
    variante = next((v for v in variantes_cv if v.chemin == base), None) or variante_cv_de_base(
        cv, variantes_cv
    )
    mots = accroche.split()
    if variante is None:
        return DiffAccroche(base=None, segments=[Segment(type="ajout", texte=" ".join(mots))])
    mots_base = macros_de(variante.tex).get("cvaccroche", "").split()
    return DiffAccroche(base=variante.chemin, segments=_diff_mot_a_mot(mots_base, mots))


def _diff_mot_a_mot(avant: list[str], apres: list[str]) -> list[Segment]:
    segments = []
    for operation, i1, i2, j1, j2 in difflib.SequenceMatcher(None, avant, apres).get_opcodes():
        if operation == "equal":
            segments.append(Segment(type="egal", texte=" ".join(apres[j1:j2])))
            continue
        if i2 > i1:
            segments.append(Segment(type="retrait", texte=" ".join(avant[i1:i2])))
        if j2 > j1:
            segments.append(Segment(type="ajout", texte=" ".join(apres[j1:j2])))
    return segments


def _version_precedente(lu: DossierLu, brouillons: Brouillons) -> VersionPrecedente | None:
    if not lu.tours:
        return None
    dernier = lu.tours[-1]
    actuels = {
        nom: valeur
        for brouillon in (brouillons.lettre, brouillons.cv)
        if brouillon is not None
        for nom, valeur in macros_de(brouillon.tex).items()
    }
    return VersionPrecedente(
        numero=dernier.numero,
        retour=dernier.retour,
        textes=[
            TexteDuTour(
                macro=macro,
                segments=_diff_mot_a_mot(
                    (getattr(dernier.avant, macro) or "").split(),
                    actuels.get(macro, "").split(),
                ),
            )
            for macro in ("motivation", "cvaccroche", "jobtitle")
        ],
    )


def _surcharges(lu: DossierLu, lettre: Brouillon | None) -> list[Surcharge]:
    """Les surcharges de la lettre, justifiées ou non, et celles déjà retirées (refusées, ou dont le
    refus reste à enregistrer)."""
    macros = macros_de(lettre.tex) if lettre else {}
    noms = (
        macros.keys() | lu.decisions_surcharges.keys() | lu.justifications.keys()
    ) & MACROS_LETTRE_JUSTIFIEES
    return [
        Surcharge(
            macro=nom,
            valeur=macros.get(nom),
            valeur_retiree=lu.valeurs_surcharges_refusees.get(nom) if nom not in macros else None,
            justification=lu.justifications.get(nom),
            decision=lu.decisions_surcharges.get(nom),
        )
        for nom in sorted(noms)
    ]


def _motifs_de_refus(
    lu: DossierLu,
    etat: EtatCandidature,
    pdf: PdfCompiles,
    passe_a_jour: bool,
    signalements: list[Signalement],
) -> list[str]:
    motifs = []
    if etat != "en_preparation":
        motifs.append("la Candidature n'est plus en préparation")
    if lu.statut != "pret_a_relire":
        motifs.append("le Dossier n'est pas prêt à relire")
    if lu.retour_en_cours is not None:
        motifs.append("une régénération est en cours")
    if lu.rapport is None:
        motifs.append("les vérifications déterministes n'ont pas été faites")
    elif not lu.rapport.reussi:
        en_echec = [c.id.value for c in lu.rapport.checks if c.status != CheckStatus.OK]
        motifs.append(f"vérification déterministe en échec : {', '.join(en_echec)}")
    if lu.passe is None:
        motifs.append("aucune Passe de vérification réussie : la relancer")
    elif not passe_a_jour:
        motifs.append(
            "la Passe de vérification ne porte pas sur les brouillons actuels : la relancer"
        )
    elif lu.passe_forcee:
        motifs.append(
            "Passe de vérification à relancer : une Fiche projet ou le contenu du CV a changé"
        )
    for document, libelle in LIBELLES.items():
        if not getattr(pdf, document):
            motifs.append(f"PDF non compilé : {libelle}")
    sans_geste = sum(1 for s in signalements if s.geste is None)
    if sans_geste:
        motifs.append(f"{sans_geste} signalement(s) sans geste")
    return motifs


def _gestes(session: Session, dossier: str) -> dict[str, Geste]:
    lignes = session.execute(
        select(GesteSurSignalement.affirmation_id, GesteSurSignalement.geste).where(
            GesteSurSignalement.dossier == dossier
        )
    )
    return {affirmation_id: geste for affirmation_id, geste in lignes}


class GesteEnregistre(BaseModel):
    """Un geste sur un signalement, avec l'affirmation signalée : une donnée d'évaluation de la
    Passe de vérification. Lu par `lister_gestes`, la source du taux live de #14
    (affirmations signalées et confirmées « À corriger » en Relecture)."""

    model_config = ConfigDict(frozen=True)

    dossier: str
    affirmation_id: str
    geste: Geste
    affirmation: str
    statut: StatutAffirmation
    code: str | None
    fiche_id: str | None
    document: str | None
    macro: str | None
    version_prompt: str
    modele: str
    trace: str | None
    fait_le: datetime


def enregistrer_geste(
    session: Session,
    depot: Depot,
    dossier: str,
    affirmation_id: str,
    geste: Geste,
    *,
    moment: datetime,
) -> None:
    """Enregistre (ou remplace) le geste de l'utilisateur sur un signalement de la dernière passe,
    tant que la Candidature est en préparation, en un upsert : deux premiers gestes simultanés ne
    se heurtent pas. Lève `RelectureTerminee`, `DossierInconnu`, `SignalementInconnu` ou
    `PropositionRefusee` (le Fait nouveau est commité et la Passe forcée n'a pas encore tourné).
    L'appelant valide la session."""
    verifier_en_preparation(depot, dossier)
    lu = lire_dossier(session, dossier)
    if lu is None:
        raise DossierInconnu(dossier)
    passe = lu.passe
    signalement = next((a for a in _a_regarder(lu) if a.id == affirmation_id), None)
    if signalement is None or (passe is None and signalement.statut != StatutAffirmation.NEGATION):
        raise SignalementInconnu(f"aucun signalement {affirmation_id} dans la passe de {dossier}")
    if (
        geste != "fait_nouveau"
        and lu.passe_forcee
        and _fait_nouveau_commite(session, dossier, affirmation_id)
    ):
        raise PropositionRefusee(
            f"le Fait nouveau de {affirmation_id} est déjà dans une Fiche projet : son geste "
            "se rouvre quand la Passe de vérification, relancée, l'aura relue"
        )
    inscrire_geste(session, dossier, passe, signalement, geste, moment=moment)


def _fait_nouveau_commite(session: Session, dossier: str, affirmation_id: str) -> bool:
    return (
        session.scalar(
            select(GesteSurSignalement.id).where(
                GesteSurSignalement.dossier == dossier,
                GesteSurSignalement.affirmation_id == affirmation_id,
                GesteSurSignalement.ajout_confirme_le.is_not(None),
            )
        )
        is not None
    )


def inscrire_geste(
    session: Session,
    dossier: str,
    passe: RapportPasse | None,
    signalement: Affirmation,
    geste: Geste,
    *,
    moment: datetime,
) -> None:
    """Enregistre (ou remplace) le geste sur un signalement de `passe`, en un upsert : celui
    d'un brouillon du Dossier comme celui d'une Réponse de formulaire (#62), dont les
    identifiants d'affirmation ne se recoupent pas (ils hachent l'emplacement).

    Le geste sur une négation honnête (statut `negation`) vient des vérifications déterministes,
    pas de la Passe : il ne dépend pas d'elle et ne porte ni version de prompt, ni modèle, ni
    trace, pour ne pas compter parmi les données d'évaluation de la Passe."""
    affirmation_id = signalement.id
    if signalement.statut == StatutAffirmation.NEGATION:
        passe = None
    valeurs = {
        "geste": geste,
        "affirmation": signalement.affirmation,
        "statut": signalement.statut.value,
        "code": signalement.code,
        "fiche_id": signalement.fiche_id,
        "document": signalement.document,
        "macro": signalement.macro,
        "version_prompt": passe.version_prompt if passe else "",
        "modele": passe.modele if passe else "",
        "trace": passe.trace if passe else None,
        "fait_le": moment.astimezone(UTC),
    }
    insert = (postgresql if session.get_bind().dialect.name == "postgresql" else sqlite).insert
    session.execute(
        insert(GesteSurSignalement)
        .values(dossier=dossier, affirmation_id=affirmation_id, **valeurs)
        .on_conflict_do_update(index_elements=["dossier", "affirmation_id"], set_=valeurs)
    )


def lister_gestes(session: Session, dossier: str | None = None) -> list[GesteEnregistre]:
    """Les gestes enregistrés (ceux d'un Dossier si `dossier` est donné), dans l'ordre où ils
    ont été faits la première fois : la vérité terrain de la Passe de vérification en live. Les
    gestes sur une négation honnête n'en sont pas (ils ne jugent pas la Passe) : ils manquent
    ici."""
    requete = (
        select(GesteSurSignalement)
        .where(GesteSurSignalement.statut != StatutAffirmation.NEGATION.value)
        .order_by(GesteSurSignalement.id)
    )
    if dossier is not None:
        requete = requete.where(GesteSurSignalement.dossier == dossier)
    return [
        GesteEnregistre(
            dossier=g.dossier,
            affirmation_id=g.affirmation_id,
            geste=g.geste,
            affirmation=g.affirmation,
            statut=StatutAffirmation(g.statut),
            code=g.code,
            fiche_id=g.fiche_id,
            document=g.document,
            macro=g.macro,
            version_prompt=g.version_prompt,
            modele=g.modele,
            trace=g.trace,
            fait_le=en_utc(g.fait_le),
        )
        for g in session.scalars(requete)
    ]
