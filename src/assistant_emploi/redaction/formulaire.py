"""Le formulaire de candidature (#62) : ce que l'utilisateur recopie ou colle dans le formulaire
d'une Offre, depuis le téléphone ou le PC. Champs usuels, prétentions, lettre en texte, et la liste
des Questions de formulaire avec leurs Réponses, ouverte jusqu'à l'Issue.

Une Question est collée par l'utilisateur ou pré-chargée depuis l'ATS de l'Offre ; sa Réponse est
générée dans le worker (`redaction.reponses`), puis validée par l'utilisateur, qui peut la
retoucher : validée, elle entre dans `reponses.md` de la Candidature par le service Dépôt (ADR
0001), où elle servira d'exemple aux questions proches. La lettre longue se demande comme une
Réponse.

Repris par la vue Envoi (#63) et la lecture des Questions dans le DOM (#65) : `lire_formulaire`
est la vue complète, `ajouter_questions` l'entrée unique de la liste.
"""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats.port import Ats, ErreurAts, QuestionAts
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.collecte.url import analyser_url_ou_rien
from assistant_emploi.depot.compilation import DocumentCompile
from assistant_emploi.depot.fichiers import Attentes, Coordonnees, ReponseEnregistree
from assistant_emploi.depot.port import Depot
from assistant_emploi.navigateur.chemins import chemin_dans_le_navigateur
from assistant_emploi.navigateur.port import PageLue
from assistant_emploi.navigateur.pre_remplissage import (
    ChampDuFormulaire,
    ChampPreRempli,
    Consigne,
    PreRemplissage,
    ReponseAPlacer,
    ValeursDuDossier,
    adaptateur_du_cadre,
    bilan_final,
    fichiers_a_joindre,
    textes_a_saisir,
)
from assistant_emploi.redaction.champs_usuels import ChampsUsuels, champs_usuels, texte_de_macro
from assistant_emploi.redaction.choix_proposes import (
    MESSAGE_ECHEC,
    MESSAGE_EN_COURS,
    ChoixPropose,
    Faits,
    Proposition,
    demande_le_profil,
    proposer_choix,
)
from assistant_emploi.redaction.lettre_texte import lettre_en_texte
from assistant_emploi.redaction.models import (
    DossierEnBase,
    Geste,
    GesteSurSignalement,
    NatureQuestion,
    OrigineQuestion,
    QuestionAChoixEnBase,
    QuestionEnBase,
    StatutReponse,
)
from assistant_emploi.redaction.pretentions import (
    PropositionPretentions,
    fourchette_annoncee,
    proposer_pretentions,
)
from assistant_emploi.redaction.questions_page import QuestionsLues, est_une_question_a_choix
from assistant_emploi.redaction.rapport import (
    Affirmation,
    CheckStatus,
    RapportPasse,
    RapportVerification,
    StatutAffirmation,
)
from assistant_emploi.redaction.relecture import Signalement, SignalementInconnu, inscrire_geste
from assistant_emploi.suivi.etats import EtatCandidature, message_formulaire_clos
from assistant_emploi.texte import normaliser_pour_comparaison

logger = logging.getLogger(__name__)

QUESTION_LETTRE_LONGUE = "Lettre de motivation (version longue)"


class DossierInconnu(LookupError):
    """Aucun Dossier de candidature pour cette Candidature (« Je postule » non enregistré)."""


class QuestionInconnue(LookupError):
    """Aucune Question de cet identifiant dans le formulaire de la Candidature."""


class QuestionEnDouble(ValueError):
    """La Question est déjà dans le formulaire de la Candidature."""


class FormulaireClos(ValueError):
    """La Candidature a atteint son Issue : sa liste de Questions est close."""


class ReponseRefusee(ValueError):
    """La Réponse ne peut pas être validée ni retouchée : le message dit pourquoi."""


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
    """Le texte actuel : rédigé par l'agent, puis retouché par l'utilisateur."""
    premier_jet: str | None
    """Le texte tel que l'agent l'a rédigé en dernier, que les retouches ne changent pas."""
    retour: str | None
    """Le retour libre de l'utilisateur donné avec la dernière régénération."""
    caracteres: int | None
    """La longueur de la Réponse, à comparer à `limite`."""
    erreur: str | None
    rapport: RapportVerification | None
    """Les vérifications déterministes du texte actuel ; absent tant qu'il n'est pas vérifié."""
    signalements: list[Signalement]
    """Les affirmations non étayées ou interdites que la Passe de vérification a trouvées dans
    le texte actuel, chacune avec le geste de l'utilisateur s'il y en a un."""
    erreur_passe: str | None
    validee_le: datetime | None
    motifs_de_refus: list[str]
    """Pourquoi la Réponse ne peut pas encore être validée ; vide si elle le peut."""

    @computed_field
    @property
    def validable(self) -> bool:
        return not self.motifs_de_refus


class QuestionAChoixLue(BaseModel):
    """Une Question à choix (#119), avec son Choix proposé ou ce qui manque pour en avoir un."""

    model_config = ConfigDict(frozen=True)

    id: int
    question: str
    options: list[str] | None
    """`None` si elles n'ont pas pu être lues (menu maison fermé)."""
    multiple: bool
    origine: OrigineQuestion
    obligatoire: bool
    proposition: Proposition
    en_cours: bool
    """Le modèle cherche encore un choix dans le Profil (#131)."""


class PretentionsDuFormulaire(BaseModel):
    model_config = ConfigDict(frozen=True)

    proposition: PropositionPretentions
    plancher: int
    figees: int | None
    """Le montant retenu pour la Candidature : figé à la première copie ou à la première
    Réponse validée, ou modifié par l'utilisateur ; la proposition peut changer ensuite (Attentes,
    texte de l'Offre), lui non."""
    retenues: int
    """Ce qu'il faut écrire dans le formulaire : `figees`, sinon la proposition."""


class LecturePage(BaseModel):
    """La dernière « Lire cette page » (#65) : l'ordre part au `pilote` (`demandee`), puis le
    worker enregistre les Questions trouvées (`lue`), ou la lecture échoue (`echec`)."""

    model_config = ConfigDict(frozen=True)

    etat: Literal["demandee", "lue", "echec"]
    demandee_le: datetime
    terminee_le: datetime | None = None
    url: str | None = None
    """La page lue : l'onglet actif du navigateur supervisé."""
    questions_trouvees: int | None = None
    """Les Questions de formulaire de la page, déjà connues comprises."""
    questions_ajoutees: int | None = None
    """Celles qui n'étaient pas encore dans le formulaire."""
    message: str | None = None
    """Pourquoi la lecture a échoué, ou ce qui manque à une lecture réussie."""
    repli: str | None = None
    """Pourquoi c'est l'onglet actif qui a été lu, et non l'onglet de la Candidature (#118)."""
    cadres_ignores: list[str] = []
    """Les hôtes des iframes visibles que l'extension n'a pas pu lire (#126)."""


class PageDeLExtension(BaseModel):
    """Ce que l'extension a lu de l'onglet de la Candidature (#126)."""

    model_config = ConfigDict(frozen=True)

    page: PageLue
    repli: str | None = None
    """Pourquoi c'est l'onglet actif qui a été lu, comme dans `LecturePage`."""
    cadres_ignores: list[str] = []
    """Les hôtes des iframes visibles qu'elle n'a pas pu lire."""


class CadreARemplir(BaseModel):
    """Le cadre du formulaire que l'extension pré-remplit (#127), et ses champs à l'ordre."""

    model_config = ConfigDict(frozen=True)

    page: str
    """L'URL de l'onglet."""
    cadre: str
    """L'URL du cadre du formulaire : la page elle-même, ou l'une de ses iframes."""
    avant: list[ChampDuFormulaire]


class FichierAJoindre(BaseModel):
    """Un PDF du Dossier que l'extension pose dans un champ, à prendre sur la route du PDF de la
    vue Envoi."""

    model_config = ConfigDict(frozen=True)

    index: int
    cle: str
    document: DocumentCompile
    nom: str


class PlanDesFichiers(BaseModel):
    model_config = ConfigDict(frozen=True)

    fichiers: list[FichierAJoindre]
    attente: float
    """Les secondes à laisser à la page après les fichiers (l'analyse du CV), avant les textes."""


class CadreAvecFichiers(CadreARemplir):
    champs: list[ChampDuFormulaire]
    """L'inventaire une fois les fichiers joints."""


class CadreRempli(CadreARemplir):
    """Ce que l'extension a fait du plan, d'où l'app tire le bilan."""

    apres: list[ChampDuFormulaire]
    """L'inventaire final."""
    fichiers: list[FichierAJoindre]
    consignes: list[Consigne]
    repli: str | None = None
    """Pourquoi c'est l'onglet actif qui a été rempli, comme dans `EtatDuPreRemplissage`."""


class EtatDuPreRemplissage(BaseModel):
    """Le dernier « Pré-remplir » (#95) : l'ordre part au `pilote` (`demande`), puis le worker
    enregistre l'état de chaque champ (`fait`), ou le pré-remplissage échoue (`echec`). Par
    l'extension (#127), seul le bilan est noté (`fait`) : un échec est montré sur le moment."""

    model_config = ConfigDict(frozen=True)

    etat: Literal["demande", "fait", "echec"]
    demande_le: datetime
    termine_le: datetime | None = None
    url: str | None = None
    """La page remplie."""
    ats: str | None = None
    champs: list[ChampPreRempli] = []
    """Chaque champ qui a un état : rempli, à vérifier, obligatoire non rempli, ou laissé tel
    que l'utilisateur l'avait saisi ; dans l'ordre de la page."""
    message: str | None = None
    """Pourquoi le pré-remplissage a échoué ou a été refusé."""
    repli: str | None = None
    """Pourquoi c'est l'onglet actif qui a été rempli, et non l'onglet de la Candidature."""


MESSAGE_PAGE_SANS_QUESTION = "Aucune Question de formulaire sur cette page."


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
    questions_a_choix: list[QuestionAChoixLue]
    lecture_page: LecturePage | None
    """La dernière « Lire cette page », absente si l'utilisateur ne l'a jamais demandée."""
    pre_remplissage: EtatDuPreRemplissage | None
    """Le dernier « Pré-remplir », absent si l'utilisateur ne l'a jamais demandé."""


class PretentionsModifiees(BaseModel):
    montant: int | None = Field(ge=1)
    """En euros bruts annuels ; `None` revient à la proposition."""


class ReponseRetouchee(BaseModel):
    reponse: str
    """Le texte retouché par l'utilisateur : il repasse les vérifications avant d'être validable."""


class GesteSurReponse(BaseModel):
    geste: Geste


class LimiteModifiee(BaseModel):
    limite: int | None = Field(ge=1)


class RegenerationDemandee(BaseModel):
    retour: str | None = None
    """Ce que l'utilisateur veut voir changer, en texte libre."""


class LettreLongueDemandee(BaseModel):
    limite: int | None = Field(default=None, ge=1)


class NouvelleQuestion(BaseModel):
    """Une Question collée par l'utilisateur, avec la limite de caractères du champ s'il y en a
    une."""

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    limite: int | None = Field(default=None, ge=1)


def lire_formulaire(session: Session, depot: Depot, dossier: str) -> Formulaire:
    """Le formulaire de la Candidature, d'après la base et le Dépôt emploi. Lève
    `DossierInconnu`, ou les erreurs de lecture du Dépôt."""
    ligne = _dossier(session, dossier)
    suivi = depot.suivi(dossier)
    attentes = depot.attentes()
    coordonnees = depot.coordonnees()
    proposition = _proposition(session, ligne, attentes)
    return Formulaire(
        dossier=dossier,
        etat=suivi.etat,
        ouvert=suivi.issue is None,
        champs_usuels=champs_usuels(coordonnees, attentes),
        pretentions=PretentionsDuFormulaire(
            proposition=proposition,
            plancher=attentes.pretentions.plancher,
            figees=ligne.pretentions,
            retenues=ligne.pretentions if ligne.pretentions is not None else proposition.montant,
        ),
        lettre_en_texte=lettre_en_texte_de(depot, dossier, coordonnees),
        questions=lister_questions(session, dossier),
        questions_a_choix=lister_questions_a_choix(
            session, dossier, _faits(session, ligne, attentes, coordonnees, suivi.offre.source)
        ),
        lecture_page=LecturePage.model_validate(ligne.lecture_page) if ligne.lecture_page else None,
        pre_remplissage=(
            EtatDuPreRemplissage.model_validate(ligne.pre_remplissage)
            if ligne.pre_remplissage
            else None
        ),
    )


def lettre_en_texte_de(depot: Depot, dossier: str, coordonnees: Coordonnees) -> str | None:
    """La lettre de la Candidature en texte, à coller dans un champ ; `None` tant qu'elle n'est
    pas écrite. Ne lit que le Dépôt emploi."""
    lettre = depot.lettre_de_candidature(dossier)
    return lettre_en_texte(lettre.tex, lettre.template_tex, coordonnees.macros) if lettre else None


def _proposition(
    session: Session, ligne: DossierEnBase, attentes: Attentes
) -> PropositionPretentions:
    texte_offre = None
    if ligne.offre_id is not None:
        texte_offre = session.get_one(OffreCanonique, ligne.offre_id).texte_retenu
    return proposer_pretentions(
        attentes.pretentions, fourchette_annoncee(texte_offre) if texte_offre else None
    )


def lister_questions(session: Session, dossier: str) -> list[QuestionLue]:
    lignes = session.scalars(
        select(QuestionEnBase).where(QuestionEnBase.dossier == dossier).order_by(QuestionEnBase.id)
    )
    return [question_lue(session, q) for q in lignes]


def _faits(
    session: Session,
    ligne: DossierEnBase,
    attentes: Attentes,
    coordonnees: Coordonnees,
    source_suivie: str,
) -> Faits:
    """Ce que les règles savent. La Source est celle de la première Apparition de l'Offre, par
    laquelle l'utilisateur l'a connue : celle du suivi est plutôt l'ATS où il postule."""
    offre = session.get(OffreCanonique, ligne.offre_id) if ligne.offre_id is not None else None
    return Faits(
        situation=attentes.situation,
        disponibilite=attentes.disponibilite,
        ville=texte_de_macro(coordonnees.ville),
        source=offre.apparitions[0].source if offre and offre.apparitions else source_suivie,
        ville_offre=offre.ville if offre else None,
    )


def lister_questions_a_choix(
    session: Session, dossier: str, faits: Faits
) -> list[QuestionAChoixLue]:
    """Les Questions à choix de la Candidature, chacune avec le Choix proposé d'après `faits`."""
    lignes = session.scalars(
        select(QuestionAChoixEnBase)
        .where(QuestionAChoixEnBase.dossier == dossier)
        .order_by(QuestionAChoixEnBase.id)
    )
    return [
        QuestionAChoixLue(
            id=q.id,
            question=q.question,
            options=q.options,
            multiple=q.multiple,
            origine=q.origine,
            obligatoire=q.obligatoire,
            proposition=_proposition_de_choix(q, faits),
            en_cours=_attend_le_modele(q),
        )
        for q in lignes
    ]


def _attend_le_modele(ligne: QuestionAChoixEnBase) -> bool:
    return ligne.etat_choix == "a_proposer" and demande_le_profil(ligne.question, ligne.options)


def _proposition_de_choix(ligne: QuestionAChoixEnBase, faits: Faits) -> Proposition:
    """Le Choix proposé par une règle ; hors des règles, celui que le modèle a tiré du Profil."""
    if _attend_le_modele(ligne):
        return Proposition(message=MESSAGE_EN_COURS)
    if demande_le_profil(ligne.question, ligne.options):
        if ligne.choix is not None:
            return Proposition(choix=ChoixPropose.model_validate(ligne.choix))
        if ligne.etat_choix == "echec":
            return Proposition(message=MESSAGE_ECHEC)
    return proposer_choix(ligne.question, ligne.options, faits)


def question_lue(session: Session, ligne: QuestionEnBase) -> QuestionLue:
    passe = RapportPasse.model_validate(ligne.passe) if ligne.passe else None
    rapport = RapportVerification.model_validate(ligne.rapport) if ligne.rapport else None
    a_regarder = _a_regarder(passe, rapport)
    gestes = _gestes(session, ligne.dossier, a_regarder)
    signalements = [Signalement(**a.model_dump(), geste=gestes.get(a.id)) for a in a_regarder]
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
        premier_jet=ligne.premier_jet,
        retour=ligne.retour,
        caracteres=len(ligne.reponse) if ligne.reponse is not None else None,
        erreur=ligne.erreur,
        rapport=rapport,
        signalements=signalements,
        erreur_passe=ligne.erreur_passe,
        validee_le=en_utc(ligne.validee_le) if ligne.validee_le else None,
        motifs_de_refus=_motifs_de_refus(ligne, rapport, passe, signalements),
    )


def _motifs_de_refus(
    ligne: QuestionEnBase,
    rapport: RapportVerification | None,
    passe: RapportPasse | None,
    signalements: Sequence[Signalement],
) -> list[str]:
    """Les mêmes garde-fous que « Marquer prête » pour le Dossier (#17) : une vérification
    déterministe en échec bloque sans exception, la Passe de vérification doit porter sur le
    texte actuel, et chaque signalement attend un geste de l'utilisateur."""
    if ligne.statut in ("a_generer", "a_verifier"):
        return ["la Réponse n'est pas encore rédigée et vérifiée"]
    if ligne.statut == "echec" or not ligne.reponse:
        return ["la Réponse n'est pas rédigée : la régénérer"]
    if ligne.statut == "validee":
        return ["la Réponse est déjà validée"]
    motifs = []
    if rapport is None:
        motifs.append("les vérifications déterministes n'ont pas été faites")
    elif not rapport.reussi:
        en_echec = [c.id.value for c in rapport.checks if c.status != CheckStatus.OK]
        motifs.append(f"vérification déterministe en échec : {', '.join(en_echec)}")
    if passe is None:
        motifs.append("aucune Passe de vérification réussie : la relancer")
    sans_geste = sum(1 for s in signalements if s.geste is None)
    if sans_geste:
        motifs.append(f"{sans_geste} signalement(s) sans geste")
    return motifs


def _a_regarder(
    passe: RapportPasse | None, rapport: RapportVerification | None
) -> list[Affirmation]:
    """Ce qui attend un geste de l'utilisateur : les signalements de la Passe, et les mentions niées
    honnêtement des vérifications déterministes (#86)."""
    return [
        *(passe.signalements if passe else []),
        *(rapport.signalements_de_negation(passe) if rapport else []),
    ]


def _gestes(session: Session, dossier: str, a_regarder: Sequence[Affirmation]) -> dict[str, Geste]:
    ids = [a.id for a in a_regarder]
    if not ids:
        return {}
    lignes = session.execute(
        select(GesteSurSignalement.affirmation_id, GesteSurSignalement.geste).where(
            GesteSurSignalement.dossier == dossier, GesteSurSignalement.affirmation_id.in_(ids)
        )
    )
    return {affirmation_id: geste for affirmation_id, geste in lignes}


def ajouter_questions(
    session: Session,
    dossier: str,
    origine: OrigineQuestion,
    questions: Sequence[QuestionAts],
    *,
    moment: datetime,
    nature: NatureQuestion = "question",
) -> list[int]:
    """L'entrée unique de la liste : ajoute les Questions que le formulaire n'a pas encore
    (même clé d'ATS, ou même texte aux espaces et à la casse près), leurs Réponses à générer ;
    renvoie les identifiants des nouvelles. L'appelant met leurs générations en file après
    avoir validé la session. Lève `DossierInconnu`."""
    _dossier(session, dossier)
    existantes = session.execute(
        select(QuestionEnBase.cle_ats, QuestionEnBase.question).where(
            QuestionEnBase.dossier == dossier
        )
    ).all()
    cles = {cle for cle, _ in existantes if cle is not None}
    textes = {_cle_de_texte(texte) for _, texte in existantes}
    nouvelles = []
    for q in questions:
        texte = " ".join(q.question.split())
        if not texte or (q.cle is not None and q.cle in cles) or _cle_de_texte(texte) in textes:
            continue
        textes.add(_cle_de_texte(texte))
        nouvelles.append(
            QuestionEnBase(
                dossier=dossier,
                nature=nature,
                question=texte,
                limite=q.limite,
                origine=origine,
                cle_ats=q.cle,
                obligatoire=q.obligatoire,
                ajoutee_le=moment.astimezone(UTC),
                statut="a_generer",
            )
        )
    session.add_all(nouvelles)
    session.flush()
    return [q.id for q in nouvelles]


def ajouter_questions_a_choix(
    session: Session,
    dossier: str,
    origine: OrigineQuestion,
    questions: Sequence[QuestionAts],
    *,
    moment: datetime,
) -> int:
    """Ajoute les Questions à choix que le formulaire n'a pas encore (même clé d'ATS, ou même texte
    à la ponctuation près) et renvoie leur nombre ; une question connue sans ses options les gagne
    si la nouvelle lecture les donne. Celles qu'aucune règle ne couvre attendent alors le modèle
    (`choix_du_profil.choix_a_proposer`), que l'appelant met en file après avoir validé la session ;
    une relecture redemande un choix en échec. Lève `DossierInconnu`."""
    _dossier(session, dossier)
    connues = list(
        session.scalars(select(QuestionAChoixEnBase).where(QuestionAChoixEnBase.dossier == dossier))
    )
    ajoutees = 0
    for q in questions:
        assert q.choix is not None
        options = list(q.choix.libelles) if q.choix.libelles is not None else None
        connue = next(
            (
                c
                for c in connues
                if (q.cle is not None and c.cle_ats == q.cle)
                or _cle_de_choix(c.question) == _cle_de_choix(q.question)
            ),
            None,
        )
        if connue is not None:
            if connue.options is None and options is not None:
                connue.options, connue.multiple = options, q.choix.multiple
            _demander_le_choix(connue)
            continue
        nouvelle = QuestionAChoixEnBase(
            dossier=dossier,
            question=" ".join(q.question.split()),
            options=options,
            multiple=q.choix.multiple,
            origine=origine,
            cle_ats=q.cle,
            obligatoire=q.obligatoire,
            ajoutee_le=moment.astimezone(UTC),
        )
        _demander_le_choix(nouvelle)
        connues.append(nouvelle)
        session.add(nouvelle)
        ajoutees += 1
    session.flush()
    return ajoutees


def _demander_le_choix(ligne: QuestionAChoixEnBase) -> None:
    if ligne.etat_choix != "fait" and demande_le_profil(ligne.question, ligne.options):
        ligne.etat_choix = "a_proposer"


def _cle_de_choix(question: str) -> str:
    """Le même intitulé vient de l'API et du DOM, qui en rend autrement la ponctuation."""
    return " ".join(re.findall(r"\w+", normaliser_pour_comparaison(question)))


def ajouter_question(
    session: Session,
    depot: Depot,
    dossier: str,
    nouvelle: NouvelleQuestion,
    *,
    moment: datetime,
    nature: NatureQuestion = "question",
) -> QuestionLue:
    """Le geste de l'utilisateur qui colle une Question (ou demande la lettre longue). Lève
    `DossierInconnu`, `FormulaireClos`, `QuestionEnDouble`."""
    verifier_ouvert(depot, dossier)
    question = QuestionAts(question=nouvelle.question, limite=nouvelle.limite)
    ids = ajouter_questions(session, dossier, "saisie", [question], moment=moment, nature=nature)
    if not ids:
        raise QuestionEnDouble(f"« {nouvelle.question} » est déjà dans le formulaire")
    return question_lue(session, session.get_one(QuestionEnBase, ids[0]))


def demander_lettre_longue(
    session: Session, depot: Depot, dossier: str, limite: int | None, *, moment: datetime
) -> QuestionLue:
    """La lettre longue, demandée comme une Réponse : elle développe la lettre du Dossier. Une
    seule par Candidature (son intitulé est celui de sa section de `reponses.md`) : une autre
    version se demande par la régénération. Lève `QuestionEnDouble`."""
    return ajouter_question(
        session,
        depot,
        dossier,
        NouvelleQuestion(question=QUESTION_LETTRE_LONGUE, limite=limite),
        moment=moment,
        nature="lettre_longue",
    )


def _cle_de_texte(question: str) -> str:
    return " ".join(question.split()).casefold()


def meme_question(une: str, autre: str) -> bool:
    """Deux intitulés de la même Question, aux espaces et à la casse près."""
    return _cle_de_texte(une) == _cle_de_texte(autre)


def regenerer(
    session: Session, depot: Depot, dossier: str, question_id: int, retour: str | None = None
) -> None:
    """Remet la Réponse à générer (après un échec, ou pour une autre rédaction), avec le
    `retour` libre de l'utilisateur s'il en donne un (la vue Envoi, #63) ; une Réponse déjà validée
    reste dans `reponses.md` jusqu'à la validation suivante. Possible aussi pendant une
    rédaction : elle est alors refaite. L'appelant met la génération en file après avoir validé
    la session."""
    verifier_ouvert(depot, dossier)
    ligne = _question(session, dossier, question_id)
    _nouvelle_demande(ligne, "a_generer")
    ligne.retour = retour.strip() or None if retour else None


def modifier_limite(
    session: Session, depot: Depot, dossier: str, question_id: int, limite: int | None
) -> QuestionLue:
    """Corrige la limite de caractères du champ (lue dans le formulaire, #65, ou saisie par
    l'utilisateur) : la Réponse est remise à générer pour la tenir. L'appelant met la génération en
    file après avoir validé la session."""
    regenerer(session, depot, dossier, question_id)
    ligne = _question(session, dossier, question_id)
    ligne.limite = limite
    session.flush()
    return question_lue(session, ligne)


def retirer_question(session: Session, dossier: str, question_id: int) -> None:
    """Retire la Question du formulaire (collée par erreur, absente du vrai formulaire) ; une
    Réponse validée reste dans `reponses.md`."""
    session.delete(_question(session, dossier, question_id))


def modifier_pretentions(session: Session, dossier: str, montant: int | None) -> None:
    """Fige `montant` pour la Candidature (la proposition copiée, ou un autre montant), ou
    revient à la proposition (`None`). L'utilisateur décide : un montant sous le plancher est gardé
    tel quel. Lève `DossierInconnu`."""
    ligne = session.get(DossierEnBase, dossier, with_for_update=True)
    if ligne is None:
        raise DossierInconnu(dossier)
    ligne.pretentions = montant


def retoucher_reponse(
    session: Session, depot: Depot, dossier: str, question_id: int, texte: str
) -> QuestionLue:
    """Remplace le texte de la Réponse par celui que l'utilisateur a retouché : il repasse les
    vérifications déterministes et la Passe de vérification (`a_verifier`) avant d'être
    validable ; le premier jet reste. L'appelant met la vérification en file après avoir validé
    la session. Lève `QuestionInconnue`, `FormulaireClos`, `ReponseRefusee`."""
    verifier_ouvert(depot, dossier)
    ligne = _question(session, dossier, question_id)
    texte = texte.strip()
    if ligne.statut == "a_generer":
        raise ReponseRefusee(f"la Réponse à la Question {question_id} est en cours de rédaction")
    if not texte:
        raise ReponseRefusee("la Réponse retouchée est vide")
    if ligne.limite is not None and len(texte) > ligne.limite:
        raise ReponseRefusee(
            f"la Réponse fait {len(texte)} caractères : la limite du champ est de "
            f"{ligne.limite} caractères"
        )
    _nouvelle_demande(ligne, "a_verifier")
    ligne.reponse = texte
    session.flush()
    return question_lue(session, ligne)


def enregistrer_geste_sur_reponse(
    session: Session,
    depot: Depot,
    dossier: str,
    question_id: int,
    affirmation_id: str,
    geste: Geste,
    *,
    moment: datetime,
) -> None:
    """Le geste de l'utilisateur sur un signalement de la Passe de vérification de la Réponse, comme
    en Relecture (#60). Lève `QuestionInconnue`, `SignalementInconnu`, `FormulaireClos`."""
    verifier_ouvert(depot, dossier)
    ligne = _question(session, dossier, question_id)
    passe = RapportPasse.model_validate(ligne.passe) if ligne.passe else None
    rapport = RapportVerification.model_validate(ligne.rapport) if ligne.rapport else None
    signalement = next((a for a in _a_regarder(passe, rapport) if a.id == affirmation_id), None)
    if signalement is None or (passe is None and signalement.statut != StatutAffirmation.NEGATION):
        raise SignalementInconnu(
            f"aucun signalement {affirmation_id} dans la passe de la Réponse {question_id}"
        )
    inscrire_geste(session, dossier, passe, signalement, geste, moment=moment)


def valider_reponse(
    session: Session,
    depot: Depot,
    dossier: str,
    question_id: int,
    *,
    moment: datetime,
    jour: date,
) -> QuestionLue:
    """Valide la Réponse telle qu'elle a été vérifiée : elle entre dans `reponses.md` de la
    Candidature (un commit du service Dépôt), où elle servira d'exemple ; une Réponse validée
    de nouveau remplace la précédente. Lève `QuestionInconnue`, `FormulaireClos`,
    `ReponseRefusee` (les motifs de `QuestionLue.motifs_de_refus`), ou les erreurs d'écriture
    du Dépôt. L'appelant valide la session."""
    verifier_ouvert(depot, dossier)
    ligne = _question(session, dossier, question_id)
    lue = question_lue(session, ligne)
    if lue.motifs_de_refus:
        raise ReponseRefusee(
            f"la Réponse à la Question {question_id} ne peut pas être validée : "
            + " ; ".join(lue.motifs_de_refus)
        )
    assert ligne.reponse is not None
    depot.ecrire_reponse(
        dossier, ReponseEnregistree(question=ligne.question, reponse=ligne.reponse, date=jour)
    )
    ligne.statut = "validee"
    ligne.validee_le = moment.astimezone(UTC)
    candidature = session.get_one(DossierEnBase, dossier, with_for_update=True)
    if candidature.pretentions is None:
        candidature.pretentions = _proposition(session, candidature, depot.attentes()).montant
    session.flush()
    return question_lue(session, ligne)


def _nouvelle_demande(ligne: QuestionEnBase, statut: StatutReponse) -> None:
    """Une nouvelle demande sur la Réponse : un travail commencé pour une plus ancienne
    n'enregistrera rien, et les reprises repartent de zéro."""
    ligne.statut = statut
    ligne.demande += 1
    ligne.reprises = 0
    ligne.erreur = None
    ligne.rapport = None
    ligne.passe = None
    ligne.erreur_passe = None


def precharger_depuis_l_ats(
    engine: Engine, registre: Mapping[str, Ats], dossier: str, *, moment: datetime
) -> list[int]:
    """Pré-charge les Questions que l'ATS de l'Offre publie (Greenhouse, Lever), à choix
    comprises, sans transaction ouverte pendant l'appel à l'ATS ; renvoie les identifiants des
    nouvelles dont les Réponses sont à générer. Une Offre d'un autre ATS, ou retirée, n'en donne
    aucune."""
    with Session(engine) as session:
        cle_ats = _cle_ats_de_l_offre(session, dossier)
    questions = _questions_de_l_ats(registre, cle_ats) if cle_ats is not None else []
    if not cle_ats or not questions:
        return []
    origine = cast(OrigineQuestion, cle_ats.split(":", 1)[0])
    with Session(engine) as session, session.begin():
        ajouter_questions_a_choix(
            session,
            dossier,
            origine,
            [q for q in questions if est_une_question_a_choix(q)],
            moment=moment,
        )
        return ajouter_questions(
            session, dossier, origine, [q for q in questions if q.choix is None], moment=moment
        )


def _cle_ats_de_l_offre(session: Session, dossier: str) -> str | None:
    offre_id = _dossier(session, dossier).offre_id
    offre = session.get(OffreCanonique, offre_id) if offre_id is not None else None
    return offre.cle_ats if offre else None


def _questions_de_l_ats(registre: Mapping[str, Ats], cle_ats: str) -> list[QuestionAts]:
    nom, slug, id_offre = cle_ats.split(":", 2)
    ats = registre.get(nom)
    return (ats.questions(slug, id_offre) or []) if ats is not None else []


def completer_les_options(
    engine: Engine, registre: Mapping[str, Ats], dossier: str, page: PageLue, lues: QuestionsLues
) -> QuestionsLues:
    """Les Questions lues dans la page, où un menu maison fermé prend ses options à l'API de
    l'ATS : celui que révèle la page ou l'une de ses iframes, sinon celui de l'Offre. Sans menu
    fermé, l'API n'est pas appelée ; en panne, les menus restent sans options."""
    if all(q.choix and q.choix.libelles is not None for q in lues.a_choix):
        return lues
    urls = dict.fromkeys([page.url, *(champ.document for champ in page.champs)])
    references = (analyser_url_ou_rien(url) for url in urls)
    cle_ats = next((r.cle_ats for r in references if r and r.cle_ats), None)
    if cle_ats is None:
        with Session(engine) as session:
            cle_ats = _cle_ats_de_l_offre(session, dossier)
    if cle_ats is None:
        return lues
    try:
        publiees = _questions_de_l_ats(registre, cle_ats)
    except ErreurAts as erreur:
        logger.warning("options des menus fermés de %s non lues : %s", dossier, erreur)
        return lues
    par_texte = {_cle_de_choix(q.question): q for q in publiees if q.choix is not None}

    def completee(lue: QuestionAts) -> QuestionAts:
        publiee = par_texte.get(_cle_de_choix(lue.question))
        if publiee is None or (lue.choix and lue.choix.libelles is not None):
            return lue
        return replace(lue, cle=publiee.cle, choix=publiee.choix)

    return replace(lues, a_choix=[completee(q) for q in lues.a_choix])


def demander_lecture_page(
    session: Session, depot: Depot, dossier: str, *, moment: datetime
) -> LecturePage:
    """« Lire cette page » : la lecture est demandée ; l'appelant met l'ordre du `pilote`, ou la
    page déjà lue par l'extension, en file après avoir validé la session. Lève `DossierInconnu`,
    `FormulaireClos`."""
    ligne = _dossier(session, dossier)
    verifier_ouvert(depot, dossier)
    lecture = LecturePage(etat="demandee", demandee_le=moment.astimezone(UTC))
    ligne.lecture_page = lecture.model_dump(mode="json")
    return lecture


def enregistrer_lecture_page(
    session: Session,
    dossier: str,
    page: PageLue,
    lues: QuestionsLues,
    *,
    moment: datetime,
    repli: str | None = None,
    cadres_ignores: Sequence[str] = (),
) -> list[int]:
    """Ajoute les Questions lues dans la page (origine `page`), à choix comprises, et note la
    lecture ; renvoie les identifiants des nouvelles dont l'appelant met les Réponses en file.
    Lève `DossierInconnu`."""
    a_choix = ajouter_questions_a_choix(session, dossier, "page", lues.a_choix, moment=moment)
    nouvelles = ajouter_questions(session, dossier, "page", lues.questions, moment=moment)
    message = None
    if lues.champs_non_tries:
        message = (
            f"{lues.champs_non_tries} champ(s) d'une ligne n'ont pas pu être triés (modèle "
            "indisponible) : relisez la page plus tard, ou collez leurs questions."
        )
    elif not lues.questions and not lues.a_choix:
        message = MESSAGE_PAGE_SANS_QUESTION
    _noter_lecture(
        session,
        dossier,
        moment,
        etat="lue",
        url=page.url,
        questions_trouvees=len(lues.questions) + len(lues.a_choix),
        questions_ajoutees=len(nouvelles) + a_choix,
        message=message,
        repli=repli,
        cadres_ignores=list(cadres_ignores),
    )
    return nouvelles


def retenir_onglet(session: Session, dossier: str, onglet: str) -> bool:
    """Retient l'onglet que le `pilote` a ouvert pour la Candidature, à la place du
    précédent ; faux pour une Candidature sans Dossier (rien à lire ni à fermer pour elle)."""
    ligne = session.get(DossierEnBase, dossier)
    if ligne is None:
        return False
    ligne.onglet = onglet
    return True


def onglet_de_la_candidature(session: Session, dossier: str) -> str | None:
    """L'onglet ouvert par le `pilote` pour la Candidature, s'il y en a un."""
    ligne = session.get(DossierEnBase, dossier)
    return ligne.onglet if ligne is not None else None


def oublier_onglet(session: Session, dossier: str) -> str | None:
    """Oublie l'onglet de la Candidature, qui est finie ; le renvoie, pour que l'appelant en
    mette la fermeture en file après avoir validé la session."""
    ligne = session.get(DossierEnBase, dossier)
    if ligne is None or ligne.onglet is None:
        return None
    onglet, ligne.onglet = ligne.onglet, None
    return onglet


def noter_echec_lecture_page(
    session: Session, dossier: str, message: str, *, moment: datetime
) -> None:
    """La lecture n'a pas eu lieu (navigateur injoignable, aucune page ouverte). Lève
    `DossierInconnu`."""
    _noter_lecture(session, dossier, moment, etat="echec", message=message)


def _noter_lecture(session: Session, dossier: str, moment: datetime, **lecture: object) -> None:
    ligne = _dossier(session, dossier)
    demandee_le = (
        LecturePage.model_validate(ligne.lecture_page).demandee_le
        if ligne.lecture_page
        else moment.astimezone(UTC)
    )
    ligne.lecture_page = LecturePage.model_validate(
        {**lecture, "demandee_le": demandee_le, "terminee_le": moment.astimezone(UTC)}
    ).model_dump(mode="json")


def demander_pre_remplissage(
    session: Session, depot: Depot, dossier: str, *, moment: datetime
) -> tuple[EtatDuPreRemplissage, ValeursDuDossier]:
    """« Pré-remplir » : le pré-remplissage est demandé ; renvoie aussi les valeurs du Dossier
    que l'ordre du `pilote` emporte, et que l'appelant met en file après avoir validé la
    session. Lève `DossierInconnu`, `FormulaireClos`, ou les erreurs de lecture du Dépôt."""
    ligne = _dossier(session, dossier)
    verifier_ouvert(depot, dossier)
    valeurs = _valeurs_du_dossier(session, depot, ligne)
    etat = EtatDuPreRemplissage(etat="demande", demande_le=moment.astimezone(UTC))
    ligne.pre_remplissage = etat.model_dump(mode="json")
    return etat, valeurs


_REPONSES_VERIFIEES: tuple[StatutReponse, ...] = ("generee", "validee")
"""Une Réponse n'est placée qu'une fois vérifiée : pas pendant sa rédaction ou ses
vérifications, ni après un échec."""


def _valeurs_du_dossier(session: Session, depot: Depot, ligne: DossierEnBase) -> ValeursDuDossier:
    """Les champs usuels, les Prétentions retenues, les Réponses vérifiées et les PDF copiés
    dans le dossier à « prête », vus par le navigateur supervisé."""
    attentes = depot.attentes()
    usuels = champs_usuels(depot.coordonnees(), attentes)
    pretentions = ligne.pretentions
    if pretentions is None:
        pretentions = _proposition(session, ligne, attentes).montant
    questions = session.scalars(
        select(QuestionEnBase)
        .where(
            QuestionEnBase.dossier == ligne.dossier,
            QuestionEnBase.statut.in_(_REPONSES_VERIFIEES),
            QuestionEnBase.reponse.is_not(None),
        )
        .order_by(QuestionEnBase.id)
    )
    pdfs = {
        pdf.document: chemin_dans_le_navigateur(f"Candidatures/{ligne.dossier}/{pdf.nom}")
        for pdf in depot.pdfs_du_dossier(ligne.dossier)
    }
    return ValeursDuDossier(
        prenom=usuels.prenom,
        nom=usuels.nom,
        email=usuels.email,
        telephone=usuels.telephone,
        linkedin=usuels.linkedin,
        github=usuels.github,
        pretentions=pretentions,
        reponses=[
            ReponseAPlacer(
                question=q.question,
                cle_ats=q.cle_ats,
                texte=q.reponse or "",
                validee=q.statut == "validee",
            )
            for q in questions
        ],
        cv=pdfs.get("cv"),
        lettre=pdfs.get("lettre"),
    )


def plan_des_fichiers(
    session: Session, depot: Depot, dossier: str, cadre: CadreARemplir
) -> PlanDesFichiers:
    """Les PDF que l'extension joint d'abord. Lève `DossierInconnu`, `FormulaireClos`,
    `PreRemplissageRefuse`, `AtsInconnu`, ou les erreurs de lecture du Dépôt."""
    adaptateur = adaptateur_du_cadre(cadre.page, cadre.cadre)
    valeurs = _valeurs_a_placer(session, depot, dossier)
    return PlanDesFichiers(
        fichiers=[
            FichierAJoindre(
                index=f.index,
                cle=f.cle,
                document="cv" if f.chemin == valeurs.cv else "lettre",
                nom=PurePosixPath(f.chemin).name,
            )
            for f in fichiers_a_joindre(adaptateur, cadre.avant, valeurs)
        ],
        attente=adaptateur.attente_apres_fichiers,
    )


def plan_des_textes(
    session: Session, depot: Depot, dossier: str, cadre: CadreAvecFichiers
) -> list[Consigne]:
    """Les textes que l'extension saisit ensuite. Lève comme `plan_des_fichiers`."""
    adaptateur = adaptateur_du_cadre(cadre.page, cadre.cadre)
    valeurs = _valeurs_a_placer(session, depot, dossier)
    return textes_a_saisir(adaptateur, cadre.avant, cadre.champs, valeurs)


def _valeurs_a_placer(session: Session, depot: Depot, dossier: str) -> ValeursDuDossier:
    ligne = _dossier(session, dossier)
    verifier_ouvert(depot, dossier)
    return _valeurs_du_dossier(session, depot, ligne)


def noter_bilan_de_l_extension(
    session: Session, dossier: str, rempli: CadreRempli, *, moment: datetime
) -> EtatDuPreRemplissage:
    """Le bilan du formulaire que l'extension vient de remplir, noté comme celui du `pilote`. Même
    après l'Issue : la page, elle, est déjà remplie. Lève `DossierInconnu`,
    `PreRemplissageRefuse`, `AtsInconnu`."""
    adaptateur = adaptateur_du_cadre(rempli.page, rempli.cadre)
    ligne = _dossier(session, dossier)
    quand = moment.astimezone(UTC)
    etat = EtatDuPreRemplissage(
        etat="fait",
        demande_le=quand,
        termine_le=quand,
        url=rempli.page,
        ats=adaptateur.nom,
        champs=bilan_final(
            rempli.avant, rempli.apres, consignes=rempli.consignes, fichiers=rempli.fichiers
        ),
        repli=rempli.repli,
    )
    ligne.pre_remplissage = etat.model_dump(mode="json")
    return etat


def enregistrer_pre_remplissage(
    session: Session,
    dossier: str,
    resultat: PreRemplissage,
    *,
    moment: datetime,
    repli: str | None = None,
) -> None:
    """Note l'état des champs que le `pilote` a pré-remplis. Lève `DossierInconnu`."""
    _noter_pre_remplissage(
        session,
        dossier,
        moment,
        etat="fait",
        url=resultat.url,
        ats=resultat.ats,
        champs=resultat.champs,
        repli=repli,
    )


def noter_echec_pre_remplissage(
    session: Session, dossier: str, message: str, *, moment: datetime
) -> None:
    """Le pré-remplissage n'a pas eu lieu (refusé, ATS inconnu, navigateur injoignable). Lève
    `DossierInconnu`."""
    _noter_pre_remplissage(session, dossier, moment, etat="echec", message=message)


def _noter_pre_remplissage(
    session: Session, dossier: str, moment: datetime, **pre_remplissage: object
) -> None:
    ligne = _dossier(session, dossier)
    demande_le = (
        EtatDuPreRemplissage.model_validate(ligne.pre_remplissage).demande_le
        if ligne.pre_remplissage
        else moment.astimezone(UTC)
    )
    ligne.pre_remplissage = EtatDuPreRemplissage.model_validate(
        {**pre_remplissage, "demande_le": demande_le, "termine_le": moment.astimezone(UTC)}
    ).model_dump(mode="json")


def verifier_ouvert(depot: Depot, dossier: str) -> None:
    """Lève `FormulaireClos` une fois l'Issue de la Candidature atteinte."""
    suivi = depot.suivi(dossier)
    if suivi.issue is not None:
        raise FormulaireClos(message_formulaire_clos(dossier, suivi.etat))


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
