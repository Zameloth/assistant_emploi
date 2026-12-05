"""Le formulaire de candidature (#62) : ce que Théo recopie ou colle dans le formulaire d'une
Offre, depuis le téléphone ou le PC. Champs usuels, prétentions, lettre en texte, et la liste
des Questions de formulaire avec leurs Réponses, ouverte jusqu'à l'Issue.

Une Question est collée par Théo ou pré-chargée depuis l'ATS de l'Offre ; sa Réponse est
générée dans le worker (`redaction.reponses`), puis validée par Théo, qui peut la retoucher :
validée, elle entre dans `reponses.md` de la Candidature par le service Dépôt (ADR 0001), où
elle servira d'exemple aux questions proches. La lettre longue se demande comme une Réponse.

Repris par la vue Envoi (#63) et la lecture des Questions dans le DOM (#65) : `lire_formulaire`
est la vue complète, `ajouter_question` et `precharger_questions` les deux entrées de la liste.
"""

import asyncio
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.port import QuestionAts, SourceQuestions
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.depot.fichiers import ContexteRedaction, ReponseEnregistree
from assistant_emploi.depot.port import Depot
from assistant_emploi.horloge import Horloge
from assistant_emploi.redaction.champs_usuels import ChampsUsuels, champs_usuels
from assistant_emploi.redaction.lettre_texte import lettre_en_texte
from assistant_emploi.redaction.models import (
    DossierEnBase,
    NatureQuestion,
    OrigineQuestion,
    QuestionEnBase,
    StatutReponse,
)
from assistant_emploi.redaction.pretentions import (
    PropositionPretentions,
    fourchette_annoncee,
    proposer_pretentions,
)
from assistant_emploi.redaction.rapport import Affirmation, RapportPasse, RapportVerification
from assistant_emploi.suivi.etats import EtatCandidature

QUESTION_LETTRE_LONGUE = "Lettre de motivation (version longue)"


class DossierInconnu(LookupError):
    """Aucun Dossier de candidature pour cette Candidature (« Je postule » non enregistré)."""


class QuestionInconnue(LookupError):
    """Aucune Question de cet identifiant dans le formulaire de la Candidature."""


class FormulaireClos(ValueError):
    """La Candidature a atteint son Issue : sa liste de Questions est close."""


class ReponseRefusee(ValueError):
    """La Réponse ne peut pas être validée (aucun texte, limite de caractères dépassée…)."""


class QuestionLue(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    dossier: str
    nature: NatureQuestion
    question: str
    limite: int | None
    origine: OrigineQuestion
    obligatoire: bool
    ajoutee_le: datetime
    statut: StatutReponse
    reponse: str | None
    """Le texte généré, ou celui que Théo a validé."""
    caracteres: int | None
    """La longueur de la Réponse, à comparer à `limite`."""
    erreur: str | None
    rapport: RapportVerification | None
    signalements: list[Affirmation]
    """Les affirmations non étayées ou interdites que la Passe de vérification y a trouvées."""
    erreur_passe: str | None
    validee_le: datetime | None


class PretentionsDuFormulaire(BaseModel):
    model_config = ConfigDict(frozen=True)

    proposition: PropositionPretentions
    plancher: int
    modifiees: int | None
    """Le montant que Théo a retenu à la place de la proposition."""
    retenues: int
    """Ce qu'il faut écrire dans le formulaire : `modifiees`, sinon la proposition."""


class Formulaire(BaseModel):
    """Ce que la vue du formulaire présente d'une Candidature."""

    model_config = ConfigDict(frozen=True)

    dossier: str
    etat: EtatCandidature
    ouvert: bool
    """Faux une fois l'Issue atteinte : la liste des Questions est close."""
    champs_usuels: ChampsUsuels
    pretentions: PretentionsDuFormulaire
    lettre_en_texte: str | None
    """Absente tant que la lettre n'est pas écrite."""
    questions: list[QuestionLue]


class PretentionsModifiees(BaseModel):
    montant: int | None = Field(ge=1)
    """En euros bruts annuels ; `None` revient à la proposition."""


class ReponseAValider(BaseModel):
    reponse: str | None = None
    """Le texte retouché par Théo ; absent, la Réponse générée telle quelle."""


class LettreLongueDemandee(BaseModel):
    limite: int | None = Field(default=None, ge=1)


class NouvelleQuestion(BaseModel):
    """Une Question collée par Théo, avec la limite de caractères du champ s'il y en a une."""

    question: str = Field(min_length=1)
    limite: int | None = Field(default=None, ge=1)


def lire_formulaire(session: Session, depot: Depot, dossier: str) -> Formulaire:
    """Le formulaire de la Candidature, d'après la base et le Dépôt emploi. Lève
    `DossierInconnu`, ou les erreurs de lecture du Dépôt."""
    ligne = _dossier(session, dossier)
    suivi = depot.suivi(dossier)
    attentes = depot.attentes()
    contexte = depot.contexte_redaction(dossier)
    texte_offre = None
    if ligne.offre_id is not None:
        texte_offre = session.get_one(OffreCanonique, ligne.offre_id).texte_le_plus_long
    proposition = proposer_pretentions(
        attentes.pretentions, fourchette_annoncee(texte_offre) if texte_offre else None
    )
    lettre = _lettre_tex(depot, dossier, contexte)
    return Formulaire(
        dossier=dossier,
        etat=suivi.etat,
        ouvert=suivi.issue is None,
        champs_usuels=champs_usuels(depot.coordonnees(), attentes),
        pretentions=PretentionsDuFormulaire(
            proposition=proposition,
            plancher=attentes.pretentions.plancher,
            modifiees=ligne.pretentions,
            retenues=ligne.pretentions if ligne.pretentions is not None else proposition.montant,
        ),
        lettre_en_texte=(
            lettre_en_texte(lettre, contexte.template_lettre.tex, depot.coordonnees().macros)
            if lettre
            else None
        ),
        questions=lister_questions(session, dossier),
    )


def lister_questions(session: Session, dossier: str) -> list[QuestionLue]:
    lignes = session.scalars(
        select(QuestionEnBase).where(QuestionEnBase.dossier == dossier).order_by(QuestionEnBase.id)
    )
    return [question_lue(q) for q in lignes]


def question_lue(ligne: QuestionEnBase) -> QuestionLue:
    passe = RapportPasse.model_validate(ligne.passe) if ligne.passe else None
    return QuestionLue(
        id=ligne.id,
        dossier=ligne.dossier,
        nature=ligne.nature,
        question=ligne.question,
        limite=ligne.limite,
        origine=ligne.origine,
        obligatoire=ligne.obligatoire,
        ajoutee_le=en_utc(ligne.ajoutee_le),
        statut=ligne.statut,
        reponse=ligne.reponse,
        caracteres=len(ligne.reponse) if ligne.reponse is not None else None,
        erreur=ligne.erreur,
        rapport=RapportVerification.model_validate(ligne.rapport) if ligne.rapport else None,
        signalements=passe.signalements if passe else [],
        erreur_passe=ligne.erreur_passe,
        validee_le=en_utc(ligne.validee_le) if ligne.validee_le else None,
    )


def ajouter_question(
    session: Session,
    depot: Depot,
    dossier: str,
    nouvelle: NouvelleQuestion,
    *,
    moment: datetime,
    nature: NatureQuestion = "question",
) -> QuestionLue:
    """Ajoute une Question collée par Théo, sa Réponse à générer (l'appelant met la génération
    en file après avoir validé la session). Lève `DossierInconnu`, `FormulaireClos`."""
    _dossier(session, dossier)
    verifier_ouvert(depot, dossier)
    ligne = QuestionEnBase(
        dossier=dossier,
        nature=nature,
        question=" ".join(nouvelle.question.split()),
        limite=nouvelle.limite,
        origine="saisie",
        obligatoire=False,
        ajoutee_le=moment.astimezone(UTC),
        statut="a_generer",
    )
    session.add(ligne)
    session.flush()
    return question_lue(ligne)


def precharger_questions(
    session: Session,
    dossier: str,
    origine: OrigineQuestion,
    questions: Sequence[QuestionAts],
    *,
    moment: datetime,
) -> list[int]:
    """Ajoute les Questions publiées par l'ATS que le formulaire n'a pas encore (reconnues à
    leur clé) ; renvoie les identifiants des nouvelles, dont les Réponses sont à générer."""
    deja = set(
        session.scalars(
            select(QuestionEnBase.cle_ats).where(
                QuestionEnBase.dossier == dossier, QuestionEnBase.cle_ats.is_not(None)
            )
        )
    )
    nouvelles = [
        QuestionEnBase(
            dossier=dossier,
            nature="question",
            question=q.question,
            limite=None,
            origine=origine,
            cle_ats=q.cle,
            obligatoire=q.obligatoire,
            ajoutee_le=moment.astimezone(UTC),
            statut="a_generer",
        )
        for q in questions
        if q.cle not in deja
    ]
    session.add_all(nouvelles)
    session.flush()
    return [q.id for q in nouvelles]


def demander_lettre_longue(
    session: Session, depot: Depot, dossier: str, limite: int | None, *, moment: datetime
) -> QuestionLue:
    """La lettre longue, demandée comme une Réponse : elle développe la lettre du Dossier."""
    return ajouter_question(
        session,
        depot,
        dossier,
        NouvelleQuestion(question=QUESTION_LETTRE_LONGUE, limite=limite),
        moment=moment,
        nature="lettre_longue",
    )


def regenerer(session: Session, depot: Depot, dossier: str, question_id: int) -> None:
    """Remet la Réponse à générer (après un échec, ou pour une autre rédaction) ; une Réponse
    déjà validée reste dans `reponses.md` jusqu'à la validation suivante. L'appelant met la
    génération en file après avoir validé la session."""
    verifier_ouvert(depot, dossier)
    ligne = _question(session, dossier, question_id)
    ligne.statut = "a_generer"
    ligne.erreur = None


def retirer_question(session: Session, dossier: str, question_id: int) -> None:
    """Retire la Question du formulaire (collée par erreur, absente du vrai formulaire) ; une
    Réponse validée reste dans `reponses.md`."""
    session.delete(_question(session, dossier, question_id))


def modifier_pretentions(session: Session, dossier: str, montant: int | None) -> None:
    """Retient `montant` à la place de la proposition, ou revient à elle (`None`). Théo décide :
    un montant sous le plancher est gardé tel quel. Lève `DossierInconnu`."""
    ligne = session.get(DossierEnBase, dossier, with_for_update=True)
    if ligne is None:
        raise DossierInconnu(dossier)
    ligne.pretentions = montant


def valider_reponse(
    session: Session,
    depot: Depot,
    dossier: str,
    question_id: int,
    reponse: str | None,
    *,
    moment: datetime,
    jour: date,
) -> QuestionLue:
    """Valide la Réponse, retouchée ou non par Théo : elle entre dans `reponses.md` de la
    Candidature (un commit du service Dépôt), où elle servira d'exemple. Une Réponse validée
    de nouveau remplace la précédente. Les rapports de vérification restent ceux du texte
    généré. Lève `QuestionInconnue`, `FormulaireClos`, `ReponseRefusee` (aucun texte, limite de
    caractères dépassée), ou les erreurs d'écriture du Dépôt. L'appelant valide la session."""
    verifier_ouvert(depot, dossier)
    ligne = _question(session, dossier, question_id)
    texte = (reponse if reponse is not None else ligne.reponse or "").strip()
    if not texte:
        raise ReponseRefusee(f"la Question {question_id} n'a pas encore de Réponse à valider")
    if ligne.limite is not None and len(texte) > ligne.limite:
        raise ReponseRefusee(
            f"la Réponse fait {len(texte)} caractères : la limite du champ est de "
            f"{ligne.limite} caractères"
        )
    depot.ecrire_reponse(
        dossier, ReponseEnregistree(question=ligne.question, reponse=texte, date=jour)
    )
    ligne.reponse = texte
    ligne.statut = "validee"
    ligne.validee_le = moment.astimezone(UTC)
    session.flush()
    return question_lue(ligne)


ATS_A_QUESTIONS: dict[str, OrigineQuestion] = {"greenhouse": "greenhouse", "lever": "lever"}
"""Les ATS dont les Questions de formulaire sont pré-chargées."""


def precharger_depuis_l_ats(
    engine: Engine, registre: Mapping[str, object], dossier: str, *, moment: datetime
) -> list[int]:
    """Pré-charge les Questions que l'ATS de l'Offre publie (Greenhouse, Lever), sans
    transaction ouverte pendant l'appel à l'ATS ; renvoie les identifiants des nouvelles, dont
    les Réponses sont à générer. Une Offre d'un autre ATS, ou retirée, n'en donne aucune."""
    with Session(engine) as session:
        offre_id = _dossier(session, dossier).offre_id
        offre = session.get(OffreCanonique, offre_id) if offre_id is not None else None
        cle_ats = offre.cle_ats if offre else None
    if cle_ats is None:
        return []
    ats, slug, id_offre = cle_ats.split(":", 2)
    origine, source = ATS_A_QUESTIONS.get(ats), registre.get(ats)
    if origine is None or not isinstance(source, SourceQuestions):
        return []
    questions = source.questions(slug, id_offre)
    if not questions:
        return []
    with Session(engine) as session, session.begin():
        return precharger_questions(session, dossier, origine, questions, moment=moment)


class PrechargeurQuestions:
    """Le pré-chargement des Questions dans le worker : `precharger_depuis_l_ats`, hors de la
    boucle d'événements."""

    def __init__(self, *, engine: Engine, registre: Mapping[str, object], horloge: Horloge):
        self._engine = engine
        self._registre = registre
        self._horloge = horloge

    async def precharger(self, dossier: str) -> list[int]:
        return await asyncio.to_thread(
            precharger_depuis_l_ats,
            self._engine,
            self._registre,
            dossier,
            moment=self._horloge.maintenant(),
        )


def verifier_ouvert(depot: Depot, dossier: str) -> None:
    """Lève `FormulaireClos` une fois l'Issue de la Candidature atteinte."""
    suivi = depot.suivi(dossier)
    if suivi.issue is not None:
        raise FormulaireClos(
            f"la Candidature {dossier} a atteint son Issue ({suivi.etat}) : ses Questions de "
            "formulaire sont closes"
        )


def _dossier(session: Session, dossier: str) -> DossierEnBase:
    ligne = session.get(DossierEnBase, dossier)
    if ligne is None:
        raise DossierInconnu(dossier)
    return ligne


def _question(session: Session, dossier: str, question_id: int) -> QuestionEnBase:
    ligne = session.get(QuestionEnBase, question_id, with_for_update=True)
    if ligne is None or ligne.dossier != dossier:
        raise QuestionInconnue(f"aucune Question {question_id} pour {dossier}")
    return ligne


def lettre_de_la_candidature(depot: Depot, dossier: str) -> str | None:
    """La source LaTeX de la lettre de la Candidature : son brouillon en préparation, puis la
    lettre commitée à « prête » qui en porte l'en-tête."""
    return _lettre_tex(depot, dossier, depot.contexte_redaction(dossier))


def _lettre_tex(depot: Depot, dossier: str, contexte: ContexteRedaction) -> str | None:
    brouillon = depot.brouillons(dossier).lettre
    if brouillon is not None:
        return brouillon.tex
    return next((lv.tex for lv in contexte.lettres_validees if lv.candidature == dossier), None)
