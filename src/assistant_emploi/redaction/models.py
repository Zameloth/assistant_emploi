"""Le Dossier de candidature en base : l'état de sa génération, ses horodatages (SLO), ses
rapports de vérification (déterministe et Passe de vérification), et les modifications de
fichiers de contenu que l'agent propose.

Les brouillons eux-mêmes vivent dans le Dépôt emploi (non commités) ; les champs JSON ne se
lisent pas ici : `assistant_emploi.redaction.dossier` les rend typés.
"""

from datetime import datetime
from typing import Any, Literal

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base
from assistant_emploi.redaction.rapport import DecisionSurProposition, StatutAffirmation

StatutGeneration = Literal["en_attente", "pret_a_relire", "echec"]
"""`en_attente` : « Je postule » est enregistré, la génération reste à faire ; `echec` : elle a
échoué après l'appel au LLM, sa cause est dans `erreur`."""

StatutModification = Literal["proposee", "annulee"] | DecisionSurProposition

Geste = Literal["a_corriger", "faux_signalement", "fait_nouveau"]
"""Le geste de l'utilisateur sur un signalement de la Passe de vérification, en Relecture (#17) :
`a_corriger` (signalement confirmé, la métrique live), `faux_signalement` (la précision),
`fait_nouveau` (le fait est vrai mais manque à la Fiche projet)."""


class DossierEnBase(Base):
    """Le Dossier de candidature d'une Candidature, une ligne par dossier de `Candidatures/`."""

    __tablename__ = "dossier_candidature"

    dossier: Mapped[str] = mapped_column(String, primary_key=True)
    """Le nom du dossier de la Candidature (`<Entreprise>_<date>`)."""
    offre_id: Mapped[int | None] = mapped_column(ForeignKey("offre_canonique.id"))
    statut: Mapped[StatutGeneration] = mapped_column(String(16))
    je_postule_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """L'instant de « Je postule » : le départ du SLO de génération du Dossier."""
    pret_a_relire_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """L'instant où le Dossier est prêt à relire : l'arrivée du SLO."""
    langue: Mapped[str | None] = mapped_column(String(8))
    variante_cv: Mapped[str | None] = mapped_column(String)
    """Le chemin du brouillon de la Variante CV dans le Dépôt emploi."""
    lettre: Mapped[str | None] = mapped_column(String)
    premier_jet: Mapped[dict[str, str | None] | None] = mapped_column(JSON)
    """`\\motivation`, `\\cvaccroche` et `\\jobtitle` tels que l'agent les a écrits, avant
    toute édition : à la génération, puis au dernier Tour de relecture (#61). La référence de
    la distance d'édition (#14)."""
    trace: Mapped[str | None] = mapped_column(String(32))
    """L'identifiant de la trace Langfuse du run de rédaction, s'il a été exporté."""
    erreur: Mapped[str | None] = mapped_column(Text)
    """La cause d'un échec de la génération."""
    reprises: Mapped[int] = mapped_column(Integer, default=0)
    """Les reprises déjà faites après une erreur transitoire du fournisseur."""
    rapport: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Le `RapportVerification` des vérifications déterministes."""
    passe: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Le `RapportPasse` de la dernière Passe de vérification réussie."""
    erreur_passe: Mapped[str | None] = mapped_column(Text)
    """La cause du dernier échec de la Passe de vérification ; vide après une passe réussie."""
    empreinte_passe: Mapped[str | None] = mapped_column(String(64))
    """L'empreinte des brouillons que `passe` a vérifiés (`empreinte_des_brouillons`)."""
    justifications: Mapped[dict[str, str] | None] = mapped_column(JSON)
    citations: Mapped[list[dict[str, str]] | None] = mapped_column(JSON)
    version_prompt: Mapped[str | None] = mapped_column(String(32))
    modele: Mapped[str | None] = mapped_column(String(256))
    variante_cv_de_base: Mapped[str | None] = mapped_column(String)
    """La Variante CV de base de l'accroche (son chemin), fixée à la génération ; absente pour
    un Dossier généré avant, ou sans Variante CV commitée."""
    decisions_surcharges: Mapped[dict[str, DecisionSurProposition] | None] = mapped_column(JSON)
    """La décision de l'utilisateur sur chaque surcharge de la lettre (`accroche`, `valeur`,
    `conclusion`), par macro ; une surcharge acceptée est justifiée, une surcharge refusée est
    retirée de la lettre. Remise à zéro quand une génération réécrit la lettre."""
    valeurs_surcharges_refusees: Mapped[dict[str, str] | None] = mapped_column(JSON)
    """La valeur de chaque surcharge au moment où l'utilisateur l'a refusée, par macro : il peut la
    rétablir en l'acceptant ensuite. Caduque, remise à zéro avec les décisions, quand une
    génération ou un Tour de relecture réécrit la lettre."""
    pretentions: Mapped[int | None] = mapped_column(Integer)
    """Les prétentions que l'utilisateur a retenues à la place de la proposition (#62), en euros
    bruts annuels ; vide, la proposition vaut."""
    retour_en_cours: Mapped[str | None] = mapped_column(Text)
    """Le retour libre de l'utilisateur dont la régénération est en cours (#61) ; vide hors d'un
    Tour de relecture en cours."""
    demande: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    """Le numéro du dernier retour : une régénération commencée pour un retour plus ancien
    n'enregistre rien. (`server_default` : la colonne est ajoutée à une table déjà remplie.)"""
    version_relue: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Les `Brouillons` tels que l'utilisateur les relisait quand il a donné son retour, figés à la
    demande : la version d'avant du tour, celle qu'un échec remet en place."""
    erreur_tour: Mapped[str | None] = mapped_column(Text)
    """La cause de l'échec de la dernière régénération ; le Dossier d'avant est resté."""
    retour_en_echec: Mapped[str | None] = mapped_column(Text)
    """Le retour de la dernière régénération en échec, gardé pour que l'utilisateur le redonne."""
    version_fiches: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    """Le nombre de Faits nouveaux confirmés sur les Fiches projet depuis le Dossier : l'empreinte
    des brouillons ne couvre pas les Fiches, que la Passe de vérification lit (#115)."""
    version_fiches_passe: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    """La `version_fiches` que la dernière Passe réussie a lue, relevée avant de lire les
    Fiches : une confirmation arrivée pendant la passe laisse `version_fiches` au-dessus, et la
    Passe suivante est forcée."""
    lecture_page: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """La dernière « Lire cette page » (#65) : demandée, lue ou en échec ;
    `assistant_emploi.redaction.formulaire.LecturePage` la rend typée."""
    onglet: Mapped[str | None] = mapped_column(String(64))
    """Le `targetId` CDP de l'onglet que le `pilote` a ouvert pour la Candidature (#118) : lu
    par « Lire cette page », fermé quand elle est envoyée ou abandonnée."""
    pre_remplissage: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Le dernier « Pré-remplir » (#95) : demandé, fait (l'état de chaque champ) ou en échec ;
    `assistant_emploi.redaction.formulaire.EtatDuPreRemplissage` le rend typé."""


class TourDeRelecture(Base):
    """Un Tour de relecture du Dossier (#61) : le retour libre de l'utilisateur et la version qu'il
    relisait, remplacée par la régénération. Le nombre de tours mesure la qualité de la
    rédaction (#14)."""

    __tablename__ = "tour_de_relecture"
    __table_args__ = (UniqueConstraint("dossier", "numero"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(ForeignKey("dossier_candidature.dossier"))
    numero: Mapped[int] = mapped_column(Integer)
    """1 pour le premier tour du Dossier, puis 2…"""
    retour: Mapped[str] = mapped_column(Text)
    motivation: Mapped[str | None] = mapped_column(Text)
    """`\\motivation` d'avant le tour, tel que l'utilisateur l'a relu."""
    cvaccroche: Mapped[str | None] = mapped_column(Text)
    jobtitle: Mapped[str | None] = mapped_column(Text)
    trace: Mapped[str | None] = mapped_column(String(32))
    """La trace Langfuse du run qui avait rédigé la version d'avant : celle que le retour
    juge."""
    fait_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """L'instant où la régénération a remplacé la version d'avant."""
    interdit_propose: Mapped[str | None] = mapped_column(Text)
    """L'ajout aux interdits stylistiques du `CLAUDE.md` que l'agent propose quand le retour
    est une remarque de style ; vide sinon."""
    decision_interdit: Mapped[DecisionSurProposition | None] = mapped_column(String(16))
    """La décision de l'utilisateur sur `interdit_propose` : seule une acceptation l'écrit au
    Dépôt."""


class ModificationDeContenu(Base):
    """Une modification d'un fichier de contenu du CV proposée par l'agent : jamais écrite dans
    le Dépôt emploi sans l'accord de l'utilisateur, présentée à part avec son diff (#8)."""

    __tablename__ = "modification_de_contenu"
    __table_args__ = (Index("ix_modification_de_contenu_dossier", "dossier"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(ForeignKey("dossier_candidature.dossier"))
    fichier: Mapped[str] = mapped_column(String)
    """Le fichier de contenu visé, par exemple `cv/fr_content.tex`."""
    avant: Mapped[str] = mapped_column(Text)
    apres: Mapped[str] = mapped_column(Text)
    diff: Mapped[str | None] = mapped_column(Text)
    """Le diff unifié ; vide si `avant` ne figure pas mot pour mot dans le fichier."""
    justification: Mapped[str] = mapped_column(Text)
    statut: Mapped[StatutModification] = mapped_column(String(16), default="proposee")
    proposee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    commit_du_depot: Mapped[str | None] = mapped_column(String)
    """Le SHA du commit du Dépôt emploi qui a appliqué la modification (acceptée), ou qui l'a
    annulée (annulée) : un retour en arrière applique son diff à l'envers. Vide pour une
    modification acceptée avant #116, ou dont l'écriture a été reprise après une panne."""


class GesteSurSignalement(Base):
    """Le geste de l'utilisateur sur un signalement de la Passe de vérification : une donnée
    d'évaluation de la passe (#14), avec l'affirmation signalée telle qu'elle était. Il porte
    aussi sur une négation honnête (statut `negation`, #86), qui vient des vérifications
    déterministes et n'est pas une donnée d'évaluation de la Passe.

    Un signalement est désigné par l'`id` de son affirmation : pour la Passe, un hash de
    l'emplacement et du fragment (une nouvelle passe peut en donner d'autres, et ses
    signalements attendent leurs gestes ; ceux des passes précédentes restent ici) ; pour une
    négation, la `cle` de l'avertissement, qui change avec le texte entier.
    """

    __tablename__ = "geste_sur_signalement"
    __table_args__ = (UniqueConstraint("dossier", "affirmation_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(ForeignKey("dossier_candidature.dossier"))
    affirmation_id: Mapped[str] = mapped_column(String(64))
    geste: Mapped[Geste] = mapped_column(String(16))
    affirmation: Mapped[str] = mapped_column(Text)
    statut: Mapped[StatutAffirmation] = mapped_column(String(16))
    """Le statut de l'affirmation signalée : `non_etayee`, `interdite` ou `negation`."""
    code: Mapped[str | None] = mapped_column(String(32))
    fiche_id: Mapped[str | None] = mapped_column(String)
    document: Mapped[str | None] = mapped_column(String(16))
    macro: Mapped[str | None] = mapped_column(String(32))
    version_prompt: Mapped[str] = mapped_column(String(32))
    modele: Mapped[str] = mapped_column(String(256))
    trace: Mapped[str | None] = mapped_column(String(32))
    """La trace Langfuse de la passe qui a fait le signalement."""
    fait_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ajout_fiche_id: Mapped[str | None] = mapped_column(String)
    """Pour un Fait nouveau confirmé (#115) : la Fiche projet où le fait a été ajouté."""
    ajout_texte: Mapped[str | None] = mapped_column(Text)
    """Le texte ajouté à la Fiche projet, tel que l'utilisateur l'a confirmé."""
    ajout_confirme_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """L'instant de la confirmation : une proposition ne se confirme qu'une fois."""


NatureQuestion = Literal["question", "lettre_longue"]
"""Une Question de formulaire, ou la lettre longue demandée comme une Réponse (#62)."""

OrigineQuestion = Literal["saisie", "greenhouse", "lever", "page"]
"""Collée par l'utilisateur (téléphone ou PC), pré-chargée depuis l'ATS de l'Offre, ou lue dans la
page du navigateur supervisé (« Lire cette page », #65)."""

StatutReponse = Literal["a_generer", "a_verifier", "generee", "echec", "validee"]
"""`a_generer` : la Réponse attend le worker ; `a_verifier` : son texte (rédigé, ou retouché
par l'utilisateur) attend les vérifications déterministes et la Passe de vérification ; `generee` :
vérifiée, elle attend la validation de l'utilisateur ; `echec` : sa cause est dans `erreur` ;
`validee` : l'utilisateur l'a validée, elle est dans `reponses.md`."""


class QuestionEnBase(Base):
    """Une Question de formulaire d'une Candidature et sa Réponse (#62)."""

    __tablename__ = "question_formulaire"
    __table_args__ = (
        Index("ix_question_formulaire_dossier", "dossier"),
        UniqueConstraint("dossier", "cle_ats"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(ForeignKey("dossier_candidature.dossier"))
    nature: Mapped[NatureQuestion] = mapped_column(String(16))
    question: Mapped[str] = mapped_column(Text)
    limite: Mapped[int | None] = mapped_column(Integer)
    """La limite de caractères du champ, si le formulaire en a une."""
    origine: Mapped[OrigineQuestion] = mapped_column(String(16))
    cle_ats: Mapped[str | None] = mapped_column(String)
    """L'identifiant du champ chez l'ATS, pour ne pas pré-charger deux fois la même question."""
    obligatoire: Mapped[bool] = mapped_column(Boolean, default=False)
    ajoutee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    statut: Mapped[StatutReponse] = mapped_column(String(16))
    reponse: Mapped[str | None] = mapped_column(Text)
    """Le texte actuel : rédigé par l'agent, puis retouché par l'utilisateur."""
    premier_jet: Mapped[str | None] = mapped_column(Text)
    """Le texte tel que l'agent l'a rédigé en dernier : la référence de la distance
    d'édition (#14, #17). Une retouche ou une validation ne le change pas."""
    retour: Mapped[str | None] = mapped_column(Text)
    """Le retour libre de l'utilisateur, donné à l'agent avec la régénération qu'il a demandée."""
    demande: Mapped[int] = mapped_column(Integer, default=0)
    """Le numéro de la dernière demande (régénération, retouche) : un travail commencé pour
    une demande plus ancienne n'enregistre rien."""
    reprises: Mapped[int] = mapped_column(Integer, default=0)
    """Les reprises déjà accordées, pour la demande en cours, après une erreur transitoire du
    fournisseur."""
    erreur: Mapped[str | None] = mapped_column(Text)
    rapport: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Le `RapportVerification` des vérifications déterministes de la Réponse."""
    passe: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Le `RapportPasse` de la Passe de vérification de la Réponse."""
    erreur_passe: Mapped[str | None] = mapped_column(Text)
    version_prompt: Mapped[str | None] = mapped_column(String(32))
    modele: Mapped[str | None] = mapped_column(String(256))
    trace: Mapped[str | None] = mapped_column(String(32))
    generee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


EtatChoix = Literal["a_proposer", "fait", "echec"]
"""Le Choix proposé tiré du Profil (#131) : `a_proposer`, il attend le worker ; `fait`, il est dans
`choix`, vide si le Profil ne donne aucune base ; `echec`, le modèle n'a pas répondu."""


class QuestionAChoixEnBase(Base):
    """Une Question à choix d'une Candidature (#119). Le Choix proposé par une règle n'est pas
    gardé : il se calcule à la lecture, et suit les Attentes. Celui que le modèle tire du Profil
    (#131) l'est."""

    __tablename__ = "question_a_choix"
    __table_args__ = (Index("ix_question_a_choix_dossier", "dossier"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(ForeignKey("dossier_candidature.dossier"))
    question: Mapped[str] = mapped_column(Text)
    options: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))
    """Dans l'ordre du formulaire ; vide tant qu'elles n'ont pas pu être lues."""
    multiple: Mapped[bool] = mapped_column(Boolean)
    origine: Mapped[OrigineQuestion] = mapped_column(String(16))
    cle_ats: Mapped[str | None] = mapped_column(String)
    """L'identifiant du champ chez l'ATS."""
    obligatoire: Mapped[bool] = mapped_column(Boolean)
    ajoutee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    etat_choix: Mapped[EtatChoix | None] = mapped_column(String(16))
    """Vide si le modèle n'a pas à proposer de choix (une règle couvre la question, ou ses options
    n'ont pas été lues)."""
    choix: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    """Le `ChoixPropose` tiré du Profil."""
    version_prompt: Mapped[str | None] = mapped_column(String(32))
    modele: Mapped[str | None] = mapped_column(String(256))
    trace: Mapped[str | None] = mapped_column(String(32))
