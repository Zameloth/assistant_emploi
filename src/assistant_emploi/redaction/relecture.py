"""La Relecture du Dossier de candidature (#60) : ce que Théo relit avant « prête », ses gestes
sur les signalements de la Passe de vérification, et les conditions de « Marquer prête ».

« Marquer prête » exige un geste sur chaque signalement de la passe à jour des brouillons, et
la réussite de chaque vérification déterministe (#17) : le contenu n'est pas bloqué, mais chaque
signalement est regardé et les données d'évaluation sont produites.
"""

import difflib
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import en_utc
from assistant_emploi.depot.brouillons import MACROS_LETTRE_JUSTIFIEES
from assistant_emploi.depot.fichiers import Brouillon, Brouillons, VarianteCvCommitee
from assistant_emploi.depot.port import Depot, Transition
from assistant_emploi.horloge import Horloge
from assistant_emploi.redaction.dossier import DossierLu, ModificationLue, lire_dossier
from assistant_emploi.redaction.latex import analyser_source
from assistant_emploi.redaction.models import (
    DecisionSurcharge,
    DossierEnBase,
    Geste,
    GesteSurSignalement,
    ModificationDeContenu,
    StatutGeneration,
)
from assistant_emploi.redaction.rapport import Affirmation, CheckStatus, RapportVerification
from assistant_emploi.suivi.cache import inscrire
from assistant_emploi.suivi.etats import EtatCandidature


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


class PreteRefusee(ValueError):
    """« Marquer prête » est refusé : le message dit pourquoi."""


class Signalement(Affirmation):
    """Une affirmation signalée par la Passe de vérification, et le geste de Théo s'il y en a."""

    geste: Geste | None = None


class PdfCompiles(BaseModel):
    cv: bool
    lettre: bool


class Segment(BaseModel):
    """Un morceau du diff de l'accroche : inchangé, ajouté ou retiré par rapport à la base."""

    type: Literal["egal", "ajout", "retrait"]
    texte: str


class Surcharge(BaseModel):
    """Une surcharge justifiée de la lettre (`\\accroche`, `\\valeur`, `\\conclusion`) : une
    proposition de l'agent, que Théo accepte ou refuse."""

    macro: str
    valeur: str | None
    """La valeur dans la lettre ; absente une fois la surcharge refusée et retirée."""
    justification: str | None
    decision: DecisionSurcharge | None


class DiffAccroche(BaseModel):
    """Le diff mot à mot de `\\cvaccroche` par rapport à la Variante CV de base."""

    base: str | None
    """Le chemin de la Variante CV de base ; aucune, toute l'accroche est un ajout."""
    segments: list[Segment]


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
    """Les affirmations non étayées ou interdites de la dernière passe, en tête de l'écran."""
    affirmations_etayees: list[Affirmation]
    rapport: RapportVerification | None
    """Le rapport des vérifications déterministes."""
    passe_a_jour: bool
    erreur_passe: str | None
    accroche: DiffAccroche | None
    """Absent tant que la Variante CV n'est pas écrite."""
    modifications_de_contenu: list[ModificationLue]
    """Les modifications de fichiers de contenu du CV proposées par l'agent, à accepter ou
    refuser."""
    surcharges: list[Surcharge]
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
) -> Relecture:
    """La Relecture du Dossier, d'après la base, l'état de la Candidature et ses brouillons tels
    qu'ils sont dans le Dépôt emploi. Lève `DossierInconnu`."""
    lu = lire_dossier(session, dossier)
    if lu is None:
        raise DossierInconnu(dossier)
    gestes = _gestes(session, dossier)
    passe_a_jour = lu.passe_a_jour(brouillons)
    signalements = [
        Signalement(**a.model_dump(), geste=gestes.get(a.id))
        for a in (lu.passe.signalements if lu.passe else [])
    ]
    pdf = PdfCompiles(
        cv=bool(brouillons.cv and brouillons.cv.pdf),
        lettre=bool(brouillons.lettre and brouillons.lettre.pdf),
    )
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
        erreur_passe=lu.erreur_passe,
        accroche=diff_accroche(brouillons.cv, variantes_cv),
        modifications_de_contenu=lu.modifications_de_contenu,
        surcharges=_surcharges(lu, brouillons.lettre),
        motifs_de_refus=_motifs_de_refus(lu, etat, pdf, passe_a_jour, signalements),
    )


def relire_dans_le_depot(session: Session, depot: Depot, dossier: str) -> Relecture:
    """La Relecture du Dossier, avec l'état et les brouillons lus dans le Dépôt emploi."""
    suivi = depot.suivi(dossier)
    return lire_relecture(
        session,
        dossier,
        etat=suivi.etat,
        brouillons=depot.brouillons(dossier),
        variantes_cv=depot.contexte_redaction(dossier).variantes_cv,
    )


def marquer_prete(session: Session, depot: Depot, dossier: str, horloge: Horloge) -> None:
    """« Marquer prête » : vérifie la Relecture, puis le Dépôt copie les PDF et commite
    « Candidature X » ; le cache des Candidatures suit aussitôt. Lève `PreteRefusee` avec ses
    motifs, `DossierInconnu`, ou les erreurs d'écriture du Dépôt. L'appelant valide la
    session."""
    relecture = relire_dans_le_depot(session, depot, dossier)
    if relecture.motifs_de_refus:
        raise PreteRefusee(f"« prête » refusée : {' ; '.join(relecture.motifs_de_refus)}")
    depot.marquer_prete(dossier, horloge.aujourd_hui())
    inscrire(session, dossier, depot.suivi(dossier))


def decider_modification(
    session: Session,
    depot: Depot,
    dossier: str,
    modification_id: int,
    decision: Literal["acceptee", "refusee"],
    *,
    etat: EtatCandidature,
) -> None:
    """Accepte ou refuse une modification de fichier de contenu proposée, une seule fois :
    acceptée, le Dépôt l'écrit dans le fichier de contenu, en un commit (les brouillons sont
    alors à recompiler et revérifier, ce que l'appelant met en file). Lève
    `RelectureTerminee`, `PropositionInconnue`, `PropositionRefusee` (déjà décidée, ou sans
    diff : le passage ne figure plus dans le fichier), ou les erreurs d'écriture du Dépôt.
    L'appelant valide la session."""
    if etat != "en_preparation":
        raise RelectureTerminee(f"la Candidature {dossier} n'est plus en préparation")
    ligne = session.get(ModificationDeContenu, modification_id, with_for_update=True)
    if ligne is None or ligne.dossier != dossier:
        raise PropositionInconnue(f"aucune modification {modification_id} pour {dossier}")
    if ligne.statut != "proposee":
        raise PropositionRefusee(f"la modification {modification_id} est déjà {ligne.statut}")
    if decision == "acceptee":
        if ligne.diff is None:
            raise PropositionRefusee(
                f"le passage à remplacer ne figure pas dans {ligne.fichier} : rien à appliquer"
            )
        depot.appliquer_modification_de_contenu(
            dossier, fichier=ligne.fichier, avant=ligne.avant, apres=ligne.apres
        )
    ligne.statut = decision


def decider_surcharge(
    session: Session,
    depot: Depot,
    dossier: str,
    macro: str,
    decision: DecisionSurcharge,
    *,
    etat: EtatCandidature,
    brouillons: Brouillons,
) -> None:
    """Accepte ou refuse une surcharge justifiée de la lettre. Refusée, elle est retirée du
    brouillon de la lettre, qui reprend le paragraphe du template (les brouillons sont alors à
    recompiler et revérifier, ce que l'appelant met en file). Lève `RelectureTerminee`,
    `DossierInconnu`, `PropositionInconnue`, ou les erreurs d'écriture du Dépôt. L'appelant
    valide la session."""
    if etat != "en_preparation":
        raise RelectureTerminee(f"la Candidature {dossier} n'est plus en préparation")
    lu = lire_dossier(session, dossier)
    if lu is None:
        raise DossierInconnu(dossier)
    if macro not in {s.macro for s in _surcharges(lu, brouillons.lettre)}:
        raise PropositionInconnue(f"aucune surcharge de \\{macro} dans la lettre de {dossier}")
    if decision == "refusee" and brouillons.lettre is not None:
        macros = _macros(brouillons.lettre.tex)
        if macros.pop(macro, None) is not None:
            depot.ecrire_lettre(dossier, macros=macros)
    ligne = session.get_one(DossierEnBase, dossier, with_for_update=True)
    ligne.decisions_surcharges = {**(ligne.decisions_surcharges or {}), macro: decision}


def abandonner(session: Session, depot: Depot, dossier: str, horloge: Horloge) -> None:
    """Abandonne la Candidature (Issue « abandonnée ») : avant « prête », le Dépôt supprime ses
    brouillons non commités. Le cache des Candidatures suit aussitôt. Lève les erreurs
    d'écriture du Dépôt (`EcritureRefusee` si la Candidature ne peut plus être abandonnée).
    L'appelant valide la session."""
    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=horloge.aujourd_hui()))
    inscrire(session, dossier, depot.suivi(dossier))


def diff_accroche(
    cv: Brouillon | None, variantes_cv: list[VarianteCvCommitee]
) -> DiffAccroche | None:
    """Le diff de l'accroche du brouillon par rapport à la Variante CV de base : parmi les
    Variantes CV commitées qui ne sont le brouillon d'aucune Candidature, celle qui s'appuie
    sur le même fichier de contenu et dont l'accroche est la plus proche (celle dont l'agent
    est vraisemblablement parti)."""
    macros = _macros(cv.tex) if cv else {}
    accroche = macros.get("cvaccroche")
    if accroche is None:
        return None
    bases = [
        (v.chemin, m)
        for v in variantes_cv
        if v.candidature is None and "cvaccroche" in (m := _macros(v.tex))
    ]
    memes = [(c, m) for c, m in bases if m.get("contentfile") == macros.get("contentfile")]
    mots = accroche.split()
    if not (memes or bases):
        return DiffAccroche(base=None, segments=[Segment(type="ajout", texte=" ".join(mots))])
    chemin, base = max(
        memes or bases,
        key=lambda b: difflib.SequenceMatcher(None, b[1]["cvaccroche"].split(), mots).ratio(),
    )
    mots_base = base["cvaccroche"].split()
    segments = []
    for operation, i1, i2, j1, j2 in difflib.SequenceMatcher(None, mots_base, mots).get_opcodes():
        if operation == "equal":
            segments.append(Segment(type="egal", texte=" ".join(mots[j1:j2])))
            continue
        if i2 > i1:
            segments.append(Segment(type="retrait", texte=" ".join(mots_base[i1:i2])))
        if j2 > j1:
            segments.append(Segment(type="ajout", texte=" ".join(mots[j1:j2])))
    return DiffAccroche(base=chemin, segments=segments)


def _macros(tex: str) -> dict[str, str]:
    return {m.nom: m.valeur for m in analyser_source(tex).macros}


def _surcharges(lu: DossierLu, lettre: Brouillon | None) -> list[Surcharge]:
    """Les surcharges justifiées de la lettre, et celles déjà refusées et retirées."""
    macros = _macros(lettre.tex) if lettre else {}
    noms = (macros.keys() | lu.decisions_surcharges.keys()) & MACROS_LETTRE_JUSTIFIEES
    return [
        Surcharge(
            macro=nom,
            valeur=macros.get(nom),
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
    for document, compile_ in (("du CV", pdf.cv), ("de la lettre", pdf.lettre)):
        if not compile_:
            motifs.append(f"le PDF {document} n'est pas compilé")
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
    Passe de vérification (#14)."""

    model_config = ConfigDict(frozen=True)

    dossier: str
    affirmation_id: str
    geste: Geste
    affirmation: str
    statut: str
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
    dossier: str,
    affirmation_id: str,
    geste: Geste,
    *,
    etat: EtatCandidature,
    moment: datetime,
) -> None:
    """Enregistre (ou remplace) le geste de Théo sur un signalement de la dernière passe, tant
    que la Candidature est en préparation (`etat`). Lève `RelectureTerminee`, `DossierInconnu`
    ou `SignalementInconnu`. L'appelant valide la session."""
    if etat != "en_preparation":
        raise RelectureTerminee(f"la Candidature {dossier} n'est plus en préparation")
    lu = lire_dossier(session, dossier)
    if lu is None:
        raise DossierInconnu(dossier)
    passe = lu.passe
    signalement = (
        next((a for a in passe.signalements if a.id == affirmation_id), None) if passe else None
    )
    if passe is None or signalement is None:
        raise SignalementInconnu(f"aucun signalement {affirmation_id} dans la passe de {dossier}")
    ligne = session.scalar(
        select(GesteSurSignalement).where(
            GesteSurSignalement.dossier == dossier,
            GesteSurSignalement.affirmation_id == affirmation_id,
        )
    ) or GesteSurSignalement(dossier=dossier, affirmation_id=affirmation_id)
    ligne.geste = geste
    ligne.affirmation = signalement.affirmation
    ligne.statut = signalement.statut.value
    ligne.code = signalement.code
    ligne.fiche_id = signalement.fiche_id
    ligne.document = signalement.document
    ligne.macro = signalement.macro
    ligne.version_prompt = passe.version_prompt
    ligne.modele = passe.modele
    ligne.trace = passe.trace
    ligne.fait_le = moment.astimezone(UTC)
    session.add(ligne)
    session.flush()


def lister_gestes(session: Session, dossier: str | None = None) -> list[GesteEnregistre]:
    """Les gestes enregistrés (ceux d'un Dossier si `dossier` est donné), dans l'ordre où ils
    ont été faits la première fois : la vérité terrain de la Passe de vérification en live."""
    requete = select(GesteSurSignalement).order_by(GesteSurSignalement.id)
    if dossier is not None:
        requete = requete.where(GesteSurSignalement.dossier == dossier)
    return [
        GesteEnregistre(
            dossier=g.dossier,
            affirmation_id=g.affirmation_id,
            geste=g.geste,
            affirmation=g.affirmation,
            statut=g.statut,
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
