"""Le rapport structuré des vérifications, repris par la génération du Dossier, la Passe de
vérification et l'écran de Relecture : typé, sérialisable (`model_dump(mode="json")`)."""

import hashlib
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, computed_field

from assistant_emploi.texte import normaliser_pour_comparaison


class CheckId(StrEnum):
    """Identifiants stables des vérifications : l'API et l'écran de Relecture s'y réfèrent."""

    COMPILATION = "compilation"
    UNE_PAGE = "une_page"
    MACROS_AUTORISEES = "macros_autorisees"
    FICHES_CITEES = "fiches_citees"
    TERMES_INTERDITS = "termes_interdits"
    ENTREPRISE_POSTE = "entreprise_poste"
    LANGUE = "langue"
    LONGUEUR_MOTIVATION = "longueur_motivation"
    TIRETS = "tirets"
    LISTES = "listes"
    CONCLUSION = "conclusion"
    LONGUEUR_REPONSE = "longueur_reponse"
    """La Réponse à une Question de formulaire tient dans la limite de caractères du champ."""
    JETONS = "jetons"
    """Aucun jeton de pseudonymisation (`[[NOM]]`…) ne reste : le modèle n'en a ni inventé ni
    abîmé (#120)."""


class CheckStatus(StrEnum):
    OK = "ok"
    ECHEC = "echec"
    NON_EVALUE = "non_evalue"
    """La vérification n'a pas pu s'exécuter (TeX absent, donnée manquante) : elle ne passe pas."""


Document = Literal["lettre", "cv", "texte_libre"]


class Detail(BaseModel):
    """Un constat localisé : où (document, macro ou texte libre) et quoi (code stable, message
    en français). Les constats de citation portent aussi `fiche_id` et `passage`."""

    code: str
    message: str
    document: Document | None = None
    macro: str | None = None
    texte_libre: str | None = None
    """Le nom du texte libre concerné (`document` vaut alors `texte_libre`)."""
    extrait: str | None = None
    cle: str | None = None
    """L'identité d'un constat qui attend un geste de l'utilisateur (`terme_en_negation`) : un hash
    de l'emplacement, du texte entier et du rang de l'occurrence, qui change avec le texte."""
    fiche_id: str | None = None
    passage: str | None = None


class Check(BaseModel):
    id: CheckId
    status: CheckStatus
    details: list[Detail] = []


class RapportVerification(BaseModel):
    checks: list[Check]
    avertissements: list[Detail] = []
    """Ce que l'utilisateur doit voir en Relecture sans que cela bloque « prête » (lettre anglaise
    dans un template français…)."""

    @computed_field
    @property
    def reussi(self) -> bool:
        """Vrai si chaque vérification passe : un échec ou une vérification non évaluée bloque."""
        return all(c.status == CheckStatus.OK for c in self.checks)

    def signalements_de_negation(self, passe: "RapportPasse | None" = None) -> list["Affirmation"]:
        """Les avertissements `terme_en_negation`, présentés comme des signalements : l'utilisateur
        les regarde et y fait un geste (le même mécanisme que ceux de la Passe) avant « prête » ou
        la validation d'une Réponse. L'identifiant est la `cle` de l'avertissement, qui change avec
        le texte. Une phrase que la `passe` signale déjà ne l'est pas deux fois : un seul geste."""
        signalements: dict[str, Affirmation] = {}
        for a in self.avertissements:
            if a.code != "terme_en_negation":
                continue
            emplacement = f"{a.document}/{a.macro or a.texte_libre}"
            identifiant = (
                a.cle
                or hashlib.sha256(f"negation\n{emplacement}\n{a.extrait}".encode()).hexdigest()[:12]
            )
            signalements[identifiant] = Affirmation(
                id=identifiant,
                affirmation=a.extrait or "",
                statut=StatutAffirmation.NEGATION,
                motif=a.message,
                code=a.code,
                document=a.document,
                macro=a.macro,
                texte_libre=a.texte_libre,
            )
        return [s for s in signalements.values() if not (passe and passe.signale_deja(s))]


# --- Passe de vérification -------------------------------------------------------------------


class StatutAffirmation(StrEnum):
    """Le statut d'une affirmation factuelle après la Passe de vérification."""

    ETAYEE = "etayee"
    """Un passage de Fiche projet (ou du `CLAUDE.md`), retrouvé mot pour mot, la soutient."""
    NON_ETAYEE = "non_etayee"
    """Aucun passage ne la soutient, ou le passage cité la contredit ou est introuvable."""
    INTERDITE = "interdite"
    """Elle nomme un sujet de la liste « pas d'expérience » ou passe outre une mise en garde
    d'une Fiche projet (section « Attention », « Ce qu'il ne faut pas survendre », ou toute
    consigne de la fiche sur ce qu'il ne faut pas affirmer)."""
    NEGATION = "negation"
    """Un sujet de la liste « pas d'expérience » nié honnêtement (`terme_en_negation`) : un
    avertissement des vérifications déterministes que l'utilisateur doit regarder, comme un
    signalement de la Passe, avant « prête » ; voir
    `RapportVerification.signalements_de_negation`."""


class Affirmation(BaseModel):
    """Une affirmation factuelle d'un texte du Dossier, rattachée à sa source.

    `id` identifie l'affirmation dans son rapport (hash de l'emplacement et du fragment). Il
    n'est pas stable d'une passe à l'autre : le modèle ne découpe pas toujours le même texte
    en affirmations de la même façon. Pour garder un geste de l'utilisateur après une édition, #61
    devra le reporter par position ou recouvrement du fragment dans le texte.
    """

    id: str
    affirmation: str
    """L'affirmation, recopiée du texte vérifié."""
    fiche_id: str | None = None
    """La Fiche projet (son identifiant) qui la soutient, ou `CLAUDE.md`."""
    passage: str | None = None
    """Le passage de cette source, recopié mot pour mot."""
    statut: StatutAffirmation
    motif: str = ""
    """Pourquoi elle est signalée (ou ce qui la soutient), en une phrase."""
    code: str | None = None
    """Le constat déterministe du code sur l'affirmation, vide s'il n'y en a pas (un seul,
    voir `passe._Constats.appliquer`) :

    - il fixe le statut : `terme_interdit` (devient interdite), `citation_absente`,
      `fiche_inconnue`, `passage_introuvable` (une affirmation dite étayée devient non
      étayée) ;
    - il laisse le statut : `fiche_inconnue` ou `passage_introuvable` sur le passage cité à
      l'appui d'un signalement, `emplacement_inconnu` ou `affirmation_introuvable` quand le
      fragment n'est pas localisé dans le texte vérifié.

    `terme_interdit` recoupe le contrôle déterministe `termes_interdits` du
    `RapportVerification` : le même terme peut donc paraître dans les deux rapports, et
    l'écran de Relecture (#60) peut les présenter ensemble. Une mention niée honnêtement
    (`occurrences_de_termes`, #86) ne reçoit pas ce code : la Passe laisse alors le statut du
    modèle, et la mention n'est qu'un avertissement `terme_en_negation` du `RapportVerification`
    (voir `signalements_de_negation`)."""
    document: Document | None = None
    macro: str | None = None
    texte_libre: str | None = None

    @property
    def signalee(self) -> bool:
        return self.statut != StatutAffirmation.ETAYEE


class RapportPasse(BaseModel):
    """Le rapport de la Passe de vérification : chaque affirmation factuelle et son statut.

    Il signale sans bloquer : `signalements` est ce que l'écran de Relecture présente en tête,
    chacun en attente d'un geste de l'utilisateur (À corriger, Faux signalement, Fait nouveau).
    """

    affirmations: list[Affirmation]
    version_prompt: str
    modele: str
    trace: str | None = None
    """L'identifiant de la trace Langfuse de la passe, si elle a été exportée : sa trace
    propre, distincte de celle de la rédaction (`DossierLu.trace`). Le taux d'affirmations
    non étayées y est posé (`langfuse.trace.metadata.taux_non_etayees`)."""

    @property
    def signalements(self) -> list[Affirmation]:
        return [a for a in self.affirmations if a.signalee]

    def signale_deja(self, negation: Affirmation) -> bool:
        """Vrai si un signalement de la passe porte sur la même phrase, au même emplacement :
        une négation que la Passe a déjà classée n'attend pas un second geste."""
        phrase = normaliser_pour_comparaison(negation.affirmation)
        emplacement = (negation.document, negation.macro, negation.texte_libre)
        return any(
            (a.document, a.macro, a.texte_libre) == emplacement
            and (a_norm := normaliser_pour_comparaison(a.affirmation))
            and (a_norm in phrase or phrase in a_norm)
            for a in self.signalements
        )

    @computed_field
    @property
    def taux_non_etayees(self) -> float:
        """La part des affirmations signalées, interdites comprises (le taux suivi en live par
        #14) ; 0 sans affirmation."""
        if not self.affirmations:
            return 0.0
        return len(self.signalements) / len(self.affirmations)


DecisionSurProposition = Literal["acceptee", "refusee"]
"""La décision de l'utilisateur sur une proposition de l'agent (modification de contenu,
surcharge)."""
