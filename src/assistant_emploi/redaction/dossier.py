"""Le Dossier de candidature en base, lu et écrit typé : « Je postule », génération, modifications
de contenu proposées. Repris par les Tours de relecture, l'écran de Relecture et « prête »."""

import hashlib
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.service import en_utc
from assistant_emploi.depot.fichiers import Brouillon, Brouillons
from assistant_emploi.depot.port import Depot
from assistant_emploi.redaction.latex import macros_de
from assistant_emploi.redaction.modeles import Citation
from assistant_emploi.redaction.models import (
    DecisionSurProposition,
    DossierEnBase,
    ModificationDeContenu,
    StatutGeneration,
    StatutModification,
    TourDeRelecture,
)
from assistant_emploi.redaction.rapport import RapportPasse, RapportVerification


class ModificationLue(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    fichier: str
    avant: str
    apres: str
    diff: str | None
    """Vide si `avant` ne figure pas mot pour mot dans le fichier : rien à appliquer."""
    justification: str
    statut: StatutModification
    proposee_le: datetime
    autres_dossiers: list[str] = []
    """Pour une modification acceptée ou annulée : les autres Dossiers en préparation qui
    chargent le même fichier de contenu, dont le CV change avec son retour en arrière."""


class PremierJet(BaseModel):
    """Les textes de l'agent avant toute édition de l'utilisateur (#14 : distance d'édition)."""

    model_config = ConfigDict(frozen=True)

    motivation: str | None = None
    cvaccroche: str | None = None
    jobtitle: str | None = None


class TourLu(BaseModel):
    """Un Tour de relecture : le retour de l'utilisateur et la version qu'il relisait (#61)."""

    model_config = ConfigDict(frozen=True)

    numero: int
    retour: str
    avant: PremierJet
    """`\\motivation`, `\\cvaccroche` et `\\jobtitle` d'avant le tour (sans PDF)."""
    trace: str | None
    """La trace Langfuse du run qui avait rédigé la version d'avant."""
    fait_le: datetime
    interdit_propose: str | None
    decision_interdit: DecisionSurProposition | None


class DossierLu(BaseModel):
    model_config = ConfigDict(frozen=True)

    dossier: str
    offre_id: int | None
    statut: StatutGeneration
    je_postule_le: datetime
    pret_a_relire_le: datetime | None
    langue: str | None
    variante_cv: str | None
    lettre: str | None
    premier_jet: PremierJet | None
    """La dernière version de l'agent : celle de la génération, puis celle du dernier Tour de
    relecture (#61) ; la référence de la distance d'édition (#14)."""
    trace: str | None
    """L'identifiant de la trace Langfuse du run de rédaction."""
    erreur: str | None
    reprises: int
    rapport: RapportVerification | None
    passe: RapportPasse | None
    """Le rapport de la dernière Passe de vérification réussie : ses signalements attendent un
    geste. Absent (passe en échec ou pas encore faite), « Marquer prête » doit être refusé
    (#60) : une panne ne doit pas contourner le geste exigé sur chaque signalement."""
    erreur_passe: str | None
    """La cause du dernier échec de la passe ; elle est alors remise en file seule."""
    empreinte_passe: str | None
    """L'empreinte des brouillons que `passe` a vérifiés."""
    justifications: dict[str, str]
    citations: list[Citation]
    version_prompt: str | None
    modele: str | None
    modifications_de_contenu: list[ModificationLue]
    variante_cv_de_base: str | None
    """La Variante CV de base de l'accroche, fixée à la génération."""
    decisions_surcharges: dict[str, DecisionSurProposition]
    """La décision de l'utilisateur sur chaque surcharge de la lettre, par macro ; acceptée, elle la
    justifie."""
    valeurs_surcharges_refusees: dict[str, str]
    """La valeur gardée de chaque surcharge refusée, par macro, que son acceptation rétablit."""
    tours: list[TourLu]
    """Les Tours de relecture, du premier au dernier : leur nombre est le compteur de tours."""
    retour_en_cours: str | None
    """Le retour libre dont la régénération est en cours ; vide sinon."""
    demande: int
    """Le numéro du dernier retour, lu avec lui (`retour_en_cours`)."""
    version_relue: Brouillons | None
    """La version que l'utilisateur relisait quand il a donné le retour en cours, figée à la
    demande."""
    erreur_tour: str | None
    """La cause de l'échec de la dernière régénération."""
    retour_en_echec: str | None
    """Le retour de la dernière régénération en échec, à redonner."""

    version_fiches: int
    version_fiches_passe: int

    @property
    def passe_forcee(self) -> bool:
        """Un Fait nouveau a été confirmé depuis la fin de lecture des Fiches de la dernière
        Passe réussie : la prochaine revérification la relance, même sur des brouillons
        inchangés (#115)."""
        return self.version_fiches > self.version_fiches_passe

    def passe_a_jour(self, brouillons: Brouillons) -> bool:
        """Vrai si `passe` porte sur ces brouillons, tels qu'ils sont dans le Dépôt : après
        une édition, ou un échec de la passe qui a suivi, l'ancien rapport est périmé et ne
        suffit pas à « Marquer prête » (#60)."""
        return self.passe is not None and self.empreinte_passe == empreinte_des_brouillons(
            brouillons
        )


def empreinte_des_brouillons(brouillons: Brouillons) -> str:
    """L'empreinte du texte que la Passe de vérification lit : la lettre et la Variante CV.
    Les Réponses n'y entrent pas : leur liste reste ouverte après « prête », jusqu'à l'Issue,
    et chacune porte sa propre passe (#62)."""
    sources = (
        brouillons.lettre.tex if brouillons.lettre else "",
        brouillons.cv.tex if brouillons.cv else "",
    )
    return hashlib.sha256("\0".join(sources).encode()).hexdigest()


def inscrire_je_postule(session: Session, dossier: str, *, offre_id: int, moment: datetime) -> None:
    """Enregistre « Je postule » : le Dossier est à générer. L'appelant commite."""
    session.add(
        DossierEnBase(
            dossier=dossier,
            offre_id=offre_id,
            statut="en_attente",
            je_postule_le=moment.astimezone(UTC),
            reprises=0,
        )
    )
    session.flush()


def lire_dossier(session: Session, dossier: str) -> DossierLu | None:
    ligne = session.get(DossierEnBase, dossier)
    if ligne is None:
        return None
    modifications = session.scalars(
        select(ModificationDeContenu)
        .where(ModificationDeContenu.dossier == dossier)
        .order_by(ModificationDeContenu.id)
    )
    return DossierLu(
        dossier=ligne.dossier,
        offre_id=ligne.offre_id,
        statut=ligne.statut,
        je_postule_le=en_utc(ligne.je_postule_le),
        pret_a_relire_le=en_utc(ligne.pret_a_relire_le) if ligne.pret_a_relire_le else None,
        langue=ligne.langue,
        variante_cv=ligne.variante_cv,
        lettre=ligne.lettre,
        premier_jet=PremierJet.model_validate(ligne.premier_jet) if ligne.premier_jet else None,
        trace=ligne.trace,
        erreur=ligne.erreur,
        reprises=ligne.reprises,
        rapport=RapportVerification.model_validate(ligne.rapport) if ligne.rapport else None,
        passe=RapportPasse.model_validate(ligne.passe) if ligne.passe else None,
        erreur_passe=ligne.erreur_passe,
        empreinte_passe=ligne.empreinte_passe,
        justifications=ligne.justifications or {},
        citations=[Citation.model_validate(c) for c in ligne.citations or []],
        version_prompt=ligne.version_prompt,
        modele=ligne.modele,
        modifications_de_contenu=[
            ModificationLue(
                id=m.id,
                fichier=m.fichier,
                avant=m.avant,
                apres=m.apres,
                diff=m.diff,
                justification=m.justification,
                statut=m.statut,
                proposee_le=en_utc(m.proposee_le),
            )
            for m in modifications
        ],
        variante_cv_de_base=ligne.variante_cv_de_base,
        decisions_surcharges=ligne.decisions_surcharges or {},
        valeurs_surcharges_refusees=ligne.valeurs_surcharges_refusees or {},
        tours=[
            TourLu(
                numero=t.numero,
                retour=t.retour,
                avant=PremierJet(
                    motivation=t.motivation, cvaccroche=t.cvaccroche, jobtitle=t.jobtitle
                ),
                trace=t.trace,
                fait_le=en_utc(t.fait_le),
                interdit_propose=t.interdit_propose,
                decision_interdit=t.decision_interdit,
            )
            for t in session.scalars(
                select(TourDeRelecture)
                .where(TourDeRelecture.dossier == dossier)
                .order_by(TourDeRelecture.numero)
            )
        ],
        retour_en_cours=ligne.retour_en_cours,
        demande=ligne.demande,
        version_relue=(
            Brouillons.model_validate(ligne.version_relue) if ligne.version_relue else None
        ),
        erreur_tour=ligne.erreur_tour,
        retour_en_echec=ligne.retour_en_echec,
        version_fiches=ligne.version_fiches,
        version_fiches_passe=ligne.version_fiches_passe,
    )


def clore_le_tour(ligne: DossierEnBase, cause: str, *, version_relue_remise: bool = True) -> None:
    """Clôt le Tour de relecture en cours sans nouvelle version : le Dossier est libéré, la
    cause notée, et le retour gardé pour que l'utilisateur le redonne. Si la version relue n'a pas
    pu être remise dans le Dépôt, elle reste figée : le tour suivant repartira d'elle, et la
    cause le dit. L'appelant commite."""
    ligne.retour_en_echec = ligne.retour_en_cours
    ligne.retour_en_cours = None
    if version_relue_remise:
        ligne.version_relue = None
    else:
        cause += (
            " ; version relue non remise : les brouillons peuvent porter le texte du tour en "
            "échec, le prochain retour repartira de la version relue"
        )
    ligne.erreur_tour = cause


def dossiers_prets_a_relire(session: Session) -> set[str]:
    """Les Candidatures dont le Dossier est prêt à relire (le badge de leur carte, tant qu'elles
    sont en préparation)."""
    return set(
        session.scalars(
            select(DossierEnBase.dossier).where(DossierEnBase.statut == "pret_a_relire")
        )
    )


def reecrire_variante_cv(
    depot: Depot, dossier: str, cv: Brouillon, langue: str | None, **remplacements: str
) -> str:
    """Réécrit la Variante CV du brouillon `cv` dans le Dépôt, macro pour macro (`contentfile`,
    `jobtitle`, `cvaccroche`), `remplacements` prenant la place de ce qu'il contient. Lève les
    erreurs d'écriture du Dépôt."""
    macros = {**macros_de(cv.tex), **remplacements}
    return depot.ecrire_variante_cv(
        dossier,
        langue=langue or "fr",
        contenu=macros.get("contentfile", ""),
        jobtitle=macros.get("jobtitle", ""),
        cvaccroche=macros.get("cvaccroche", ""),
    )
