"""Choix proposés par règles pour les Questions à choix (#119), sans modèle. Ce qu'aucune règle ne
couvre va au modèle, qui lit le Profil (`choix_du_profil`, #131).

Une règle reconnaît le sujet de la question, puis prend le fait qui y répond dans l'ordre des
replis : le bloc « situation » des Attentes, puis un fait explicite du Profil. Sans fait, ou si la
question ou ses options ne se lisent pas sûrement, il n'y a pas de Choix proposé, et le message dit
quel champ des Attentes ajouter. Jamais d'option par défaut : une option fausse, recopiée sans être
relue, coûterait plus cher qu'une option manquante.

Reconnaître un mot ne suffit pas : la règle attend le verbe de la question (« êtes-vous autorisé »,
« aurez-vous besoin », « êtes-vous prêt à »), car « votre autorisation est-elle temporaire ? » ou
« avez-vous déjà déménagé ? » n'ont pas la même réponse.

Les consentements et les questionnaires de diversité ne reçoivent jamais de proposition : ils se
reconnaissent avant tout autre sujet, d'après la question comme d'après ses options.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import Literal

from pydantic import BaseModel, ConfigDict

from assistant_emploi.collecte.ats.texte import lieu_hors_france
from assistant_emploi.collecte.vocabulaire import SOURCE_MANUELLE, Teletravail, libelle
from assistant_emploi.depot.fichiers import ParPays, Situation
from assistant_emploi.suivi.import_candidatures import SOURCE_INCONNUE
from assistant_emploi.texte import detecter_langue, normaliser_pour_comparaison

SourceDuChoix = Literal["attentes", "profil", "offre"]


class ChoixPropose(BaseModel):
    model_config = ConfigDict(frozen=True)

    option: str
    """L'option telle que le formulaire l'écrit, ou un texte libre si ses options n'ont pas pu être
    lues."""
    justification: str
    source: SourceDuChoix
    doute: str | None = None
    """Ce que l'utilisateur doit vérifier avant de suivre la proposition."""


class Proposition(BaseModel):
    """Un Choix proposé, ou le message qui dit pourquoi il n'y en a pas."""

    model_config = ConfigDict(frozen=True)

    choix: ChoixPropose | None = None
    message: str | None = None


@dataclass(frozen=True)
class Faits:
    """Ce que l'assistant sait pour répondre, hors de tout jugement sur le Profil."""

    situation: Situation
    disponibilite: str
    ville: str | None = None
    """La ville du Profil."""
    source: str | None = None
    """La Source par laquelle l'Offre a été connue."""
    ville_offre: str | None = None


class Sujet(Enum):
    CONSENTEMENT = auto()
    DIVERSITE = auto()
    AUTORISATION = auto()
    VISA = auto()
    AUTORISATION_SANS_VISA = auto()
    """« … sans sponsorship » : autorisé, et sans besoin de visa."""
    RELOCATION = auto()
    TELETRAVAIL = auto()
    DISPONIBILITE = auto()
    CONNU_PAR = auto()


_CONSENTEMENT = re.compile(
    r"^(?:i|je|j'\w+|by|en (?:cochant|soumettant|envoyant))\b|"
    r"\b(?:privacy|confidentialite|consent\w*|rgpd|gdpr|agree|acknowledge\w*|i accept|j'accepte|"
    r"certif(?:y|ie)|confirm\w*|understand|terms (?:and|of|&)|conditions generales|"
    r"conditions d'utilisation|(?:vos|mes|tes) donnees|donnees personnelles|personal data|"
    r"(?:authori[sz]e|allow) (?:us|me)|nous autorise\w*|contact you|vous (?:re)?contacter|"
    r"talent (?:pool|community)|vivier|newsletter|i have read|j'ai lu)\b"
)
"""Une phrase à la première personne (« I confirm… ») est une déclaration, pas une question."""
_DIVERSITE = re.compile(
    r"\b(?:gender|genre|sexe?|sexual\w*|orientation sexuelle|pronouns?|pronoms?|races?|racial\w*|"
    r"ethni\w*|veteran\w*|disab\w*|handicap\w*|rqth|lgbt\w*|trans(?:gender)?|hispanic|latin[oax]|"
    r"identif(?:y|iez)|accommodations?|amenagements?|religi\w*|"
    r"diversity|diversite|eeoc?|self[- ]identif\w*)\b"
)
_REFUS_DE_DIRE = re.compile(
    r"\b(?:self[- ]identify|(?:wish|want|prefer) (?:not )?to (?:answer|say|disclose|self)|"
    r"prefer not|ne souhaite pas (?:repondre|le dire|preciser))\b"
)
"""L'option propre aux questionnaires de diversité."""

_AUTORISATION = re.compile(
    r"\bare you\b.{0,40}\b(?:authori[sz]ed|eligible|permitted|allowed|able) "
    r"(?:to )?(?:\w+ )?work\b|"
    r"\b(?:do|have) you\b.{0,40}\b(?:right|authori[sz]ation) to (?:\w+ )?work\b|"
    r"\b(?:do|have) you\b.{0,40}\bwork authori[sz]ation\b|"
    r"\b(?:etes|seriez)[- ]vous\b.{0,30}\bautorise\w*(?:\(e\))? a (?:y )?travailler\b|"
    r"\b(?:avez|disposez|possedez)[- ]vous\b.{0,40}"
    r"\b(?:autorisation|droit) de travail(?:ler)?\b"
)
_TRAVAILLER = re.compile(r"\b(?:work\w*|travail\w*|employ\w*|emploi)\b")
_VISA = re.compile(r"\b(?:visas?|sponsor\w*|parrainage|titre de sejour|permis de travail)\b")
_BESOIN = re.compile(
    r"\b(?:needs?|needing|requires?|requiring|besoin|necessite[rz]?|requier\w*|requerir|"
    r"requerrez|faut-il)\b"
)
_SANS = re.compile(r"\b(?:without|sans)\b")
_MAINTENANT_OU_PLUS_TARD = re.compile(
    r"\b(?:now|currently|maintenant|actuellement) (?:or|ou) "
    r"(?:in the future|later|(?:a l'avenir|dans le futur|plus tard))\b"
)
_OU = re.compile(r"\b(?:or|ou|and|et)\b")
_PRET_A = re.compile(
    r"\b(?:comfortable|willing|open|ready|able|happy|okay|ok|interested|accept|consider|"
    r"(?:would|could|can) you (?:relocate|work)|prete?(?:\(e\))?|ouverte?(?:\(e\))?|disposee?|"
    r"mobile|d'accord|a l'aise|accept\w+|souhait\w*|convien\w*|envisag\w*)\b"
)
_RELOCATION = re.compile(
    r"\b(?:relocat\w*|relocalis\w*|demenage\w*|mobil(?:e|ite) geographique\w*)\b"
)
_AIDE = re.compile(r"\b(?:assistance|package|support|aide|prise en charge|reimburs\w*)\b")
_RESIDENCE = re.compile(r"\b(?:live|living|reside|based|located|habit\w*|resid\w*|base[es]?)\b")
_TELETRAVAIL = re.compile(
    r"\b(?:teletravail\w*|remote\w*|hybrid\w*|on-?site|in[- ]office|in[- ]person|presentiel|"
    r"sur site)\b"
)
_DISPONIBILITE = re.compile(
    r"\b(?:start date|notice period|preavis|earliest|disponibilite|date de debut|"
    r"when (?:can|could|would|are) you (?:be )?(?:able to |available to )?(?:start|join|available)|"
    r"(?:available|able) to start|disponible (?:immediatement|des|a partir)|"
    r"quand (?:pouvez|pourriez|seriez|etes)[- ]vous)\b"
)
_AUTRE_DEMANDE = re.compile(
    r"\b(?:travel\w*|deplace\w*|week-?ends?|astreintes?|on-?call|nights?|nuits?|shifts?|overtime|"
    r"temporary|temporaire\w*|expir\w*)\b"
)
"""Ce que la question demande en plus, ou à la place, et que les Attentes ne disent pas."""
_PREFERENCE = re.compile(
    r"\b(?:prefer\w*|souhait\w*|ideal\w*|looking for|want|recherch\w*|voulez|voudriez)\b"
)
_CONNU_PAR = re.compile(
    r"\b(?:how|where) did you (?:first )?(?:hear|find|learn|discover|see)\b|"
    r"\b(?:comment|ou) (?:avez[- ]vous|as[- ]tu) (?:\w+ )?(?:connu|entendu|decouvert|trouve|vu)\b"
)
_NEGATION = re.compile(r"\b(?:not|unable|cannot|can't|don't|aren't|pas|incapable|impossible)\b")
_EXPERIENCE = re.compile(r"\b(?:experiences?|years|annees|annee|worked|travaille avec|built)\b")
"""Une question sur le parcours n'est pas une question de situation (« experience with visa… »,
« managing remote teams »)."""


def sujet_de(question: str, options: Sequence[str] | None = None) -> Sujet | None:
    """Ce que demande la question, si une règle le connaît."""
    q = normaliser_pour_comparaison(question).strip()
    libelles = [normaliser_pour_comparaison(o) for o in options or ()]
    if _DIVERSITE.search(q) or any(_REFUS_DE_DIRE.search(o) for o in libelles):
        return Sujet.DIVERSITE
    if any(_CONSENTEMENT.search(t) for t in (q, *libelles)):
        return Sujet.CONSENTEMENT
    if _CONNU_PAR.search(q):
        return Sujet.CONNU_PAR
    if _EXPERIENCE.search(q) or _AUTRE_DEMANDE.search(q):
        return None
    if _VISA.search(q):
        return _sujet_du_visa(q)
    if _AUTORISATION.search(q):
        return Sujet.AUTORISATION
    if _RELOCATION.search(q):
        voulue = _PRET_A.search(q) and not _BESOIN.search(q) and not _AIDE.search(q)
        return Sujet.RELOCATION if voulue else None
    if _DISPONIBILITE.search(q):
        return Sujet.DISPONIBILITE
    rythmes = {mode for o in options or () for mode in _modes_nommes(o)}
    if _PREFERENCE.search(q) and (_TELETRAVAIL.search(q) or len(rythmes) > 1):
        return Sujet.TELETRAVAIL
    if _TELETRAVAIL.search(q) and _PRET_A.search(q):
        return Sujet.TELETRAVAIL
    return None


def demande_le_profil(question: str, options: Sequence[str] | None) -> bool:
    """Aucune règle ne couvre la question, et ses options sont lues : le modèle peut y chercher un
    choix d'après le Profil (#131). Jamais un consentement ni un questionnaire de diversité."""
    return bool(options) and sujet_de(question, options) is None


def _sujet_du_visa(q: str) -> Sujet | None:
    if not _TRAVAILLER.search(q) and "sponsor" not in q:
        return None
    if _SANS.search(q):
        return Sujet.AUTORISATION_SANS_VISA
    # « Êtes-vous autorisé à travailler, ou aurez-vous besoin d'un visa ? » : deux questions.
    deux_questions = _AUTORISATION.search(q) and _OU.search(_MAINTENANT_OU_PLUS_TARD.sub("", q))
    return Sujet.VISA if _BESOIN.search(q) and not deux_questions else None


MESSAGES_JAMAIS = {
    Sujet.CONSENTEMENT: "À toi de voir : un consentement ne se propose jamais.",
    Sujet.DIVERSITE: "À toi de voir : un questionnaire de diversité ne se remplit jamais pour toi.",
}
MESSAGE_HORS_REGLES = "À toi de voir : aucun champ des Attentes ne répond à cette question."
MESSAGE_EN_COURS = "Je cherche un choix dans ton Profil…"
MESSAGE_ECHEC = "À toi de voir : le modèle n'a pas répondu. Relis la page pour réessayer."
MESSAGE_FORMULATION = "À toi de voir : la question n'est pas assez claire pour proposer un choix."
MESSAGE_OPTIONS = "À toi de voir : aucune option ne correspond sûrement à ce que je sais."
_OPTIONS_NON_LUES = "Les options du menu n'ont pas pu être lues : choisis la plus proche."


def _a_completer(champ: str) -> str:
    return f"À toi de voir — ajoute « {champ} » aux Attentes pour que je le propose."


class _SansBase(Exception):
    """Aucun Choix proposé ; le texte de l'exception est le message à l'utilisateur."""


@dataclass(frozen=True)
class _Fait:
    """Ce qui répond à la question, avant d'en chercher l'option."""

    valeur: bool | str
    """Oui ou non, ou le texte à proposer faute d'options."""
    justification: str
    source: SourceDuChoix = "attentes"
    doute: str | None = None
    reconnait: Callable[[str], bool] | None = None
    """Pour un texte : l'option dit-elle ce fait ?"""


def proposer_choix(question: str, options: Sequence[str] | None, faits: Faits) -> Proposition:
    """Le Choix proposé, ou pourquoi il n'y en a pas ; `options` à `None` si elles n'ont pas pu
    être lues (menu maison fermé)."""
    sujet = sujet_de(question, options)
    if sujet is None:
        return Proposition(message=MESSAGE_HORS_REGLES)
    if sujet in MESSAGES_JAMAIS:
        return Proposition(message=MESSAGES_JAMAIS[sujet])
    try:
        fait = _fait(sujet, question, options, faits)
        option, doute = _option(fait, question, options)
    except _SansBase as sans_base:
        return Proposition(message=str(sans_base))
    doutes = [d for d in (fait.doute, doute) if d]
    return Proposition(
        choix=ChoixPropose(
            option=option,
            justification=fait.justification,
            source=fait.source,
            doute=" ".join(doutes) or None,
        )
    )


def _fait(sujet: Sujet, question: str, options: Sequence[str] | None, faits: Faits) -> _Fait:
    if sujet is Sujet.CONNU_PAR:
        return _connu_par(faits)
    if sujet is Sujet.DISPONIBILITE:
        return _disponibilite(question, options, faits)
    if _NEGATION.search(normaliser_pour_comparaison(question)):
        raise _SansBase(MESSAGE_FORMULATION)
    if sujet is Sujet.RELOCATION:
        return _relocation(question, faits)
    if sujet is Sujet.TELETRAVAIL:
        return _teletravail(question, options, faits)
    return _droit_au_travail(sujet, question, faits)


# --- autorisation de travail et visa ----------------------------------------

Pays = Literal["france", "ue", "royaume_uni", "suisse", "etats_unis", "canada"]

_PAYS: dict[Pays, tuple[str, re.Pattern[str]]] = {
    "france": ("en France", re.compile(r"\b(?:france|francais\w*|french|paris|ile-de-france)\b")),
    "ue": (
        "dans l'Union européenne",
        re.compile(
            r"\b(?:union europeenne|european union|ue|eu|eea|europe|schengen|allemagne|germany|"
            r"espagne|spain|belgique|belgium|italie|italy|pays-bas|netherlands|irlande(?! du nord)|"
            r"(?<!northern )ireland|luxembourg|portugal|pologne|poland|suede|sweden|danemark|"
            r"denmark|finlande|finland|autriche|austria)\b"
        ),
    ),
    "royaume_uni": (
        "au Royaume-Uni",
        re.compile(
            r"\b(?:royaume-uni|united kingdom|uk|grande-bretagne|great britain|england|london|"
            r"londres|irlande du nord|northern ireland)\b"
        ),
    ),
    "suisse": ("en Suisse", re.compile(r"\b(?:suisse|switzerland|swiss)\b")),
    "etats_unis": ("aux États-Unis", re.compile(r"\b(?:etats-unis|united states|usa|h-?1b)\b")),
    "canada": ("au Canada", re.compile(r"\b(?:canada|canadian|canadien\w*|quebec)\b")),
}
"""Chaque pays d'un fait par pays : son nom dans une justification, et ce qui le reconnaît."""
_SIGLE_ETATS_UNIS = re.compile(r"(?<![\w.])U\.?S\.?(?:A\.?)?(?!\w)")
"""Cherché dans le texte d'origine : sans les majuscules, c'est le mot « us »."""
_DEBUT_DE_PHRASE = re.compile(r"(?:^|[.?!:]\s+)\W*\w+")


def _nomme_un_lieu(question: str) -> bool:
    """La question porte-t-elle un nom propre, peut-être un lieu ? Dans le doute, oui : la casse
    d'un titre suffit."""
    return re.search(r"\b[A-ZÀ-Ý]\w", _DEBUT_DE_PHRASE.sub("", question)) is not None


def _pays_nommes(texte: str) -> list[Pays]:
    normalise = normaliser_pour_comparaison(texte)
    return [
        pays
        for pays, (_, motif) in _PAYS.items()
        if motif.search(normalise) or (pays == "etats_unis" and _SIGLE_ETATS_UNIS.search(texte))
    ]


def _pays_de(question: str, ville_offre: str | None) -> tuple[list[Pays], str | None]:
    """Les pays sur lesquels porte la question, et le doute s'ils sont déduits. Une question qui
    n'en nomme pas porte sur celui de l'Offre : la France, sauf si son lieu dit autre chose."""
    if nommes := _pays_nommes(question):
        return nommes, None
    if _nomme_un_lieu(question):
        raise _SansBase(MESSAGE_HORS_REGLES)
    if ville_offre and (de_l_offre := _pays_nommes(ville_offre)):
        return de_l_offre, f"La question ne nomme pas le pays : l'Offre est à « {ville_offre} »."
    if ville_offre and lieu_hors_france(ville_offre):
        raise _SansBase(MESSAGE_HORS_REGLES)
    return ["france"], "La question ne nomme pas le pays : vérifie que l'Offre est en France."


def _par_pays(champ: str, valeurs: ParPays, pays: Sequence[Pays], *, si_ue: bool) -> bool:
    """La valeur commune aux pays demandés. `si_ue` est celle que l'Union européenne transmet à
    la France (le droit d'y travailler, l'absence de besoin de visa) ; l'inverse n'en dit rien."""
    connues = set()
    for p in pays:
        valeur = getattr(valeurs, p)
        if valeur is None and p == "france" and valeurs.ue is si_ue:
            valeur = si_ue
        if valeur is None:
            raise _SansBase(_a_completer(f"situation.{champ}.{p}"))
        connues.add(valeur)
    if len(connues) > 1:
        raise _SansBase(MESSAGE_FORMULATION)
    return connues.pop()


def _droit_au_travail(sujet: Sujet, question: str, faits: Faits) -> _Fait:
    pays, doute = _pays_de(question, faits.ville_offre)
    ou = " et ".join(_PAYS[p][0] for p in pays)
    situation = faits.situation
    autorise = besoin = None
    if sujet is not Sujet.VISA:
        autorise = _par_pays(
            "autorisation_travail", situation.autorisation_travail, pays, si_ue=True
        )
    if sujet is not Sujet.AUTORISATION:
        besoin = _par_pays("besoin_visa", situation.besoin_visa, pays, si_ue=False)
    dits = []
    if autorise is not None:
        dits.append(f"{'autorisé' if autorise else 'pas autorisé'} à travailler {ou}")
    if besoin is not None:
        dits.append(f"{'besoin' if besoin else 'pas besoin'} d'un visa {ou}")
    valeur = bool(besoin) if sujet is Sujet.VISA else bool(autorise) and not besoin
    return _Fait(valeur, f"Tes Attentes : {', '.join(dits)}.", doute=doute)


# --- relocation, télétravail, disponibilité, Source --------------------------


def _nomme(texte: str, lieu: str) -> bool:
    """Le texte nomme-t-il le lieu, en mot entier ?"""
    cherche = re.escape(normaliser_pour_comparaison(lieu).strip())
    return bool(cherche) and bool(
        re.search(rf"(?<!\w){cherche}(?!\w)", normaliser_pour_comparaison(texte))
    )


def _relocation(question: str, faits: Faits) -> _Fait:
    relocation = faits.situation.relocation
    # « Habitez-vous la région, ou êtes-vous prêt à déménager ? » : y habiter répond oui aussi.
    ou_y_habiter = _RESIDENCE.search(normaliser_pour_comparaison(question)) is not None
    if relocation is not None and relocation.ouverte:
        ou = question if _nomme_un_lieu(question) else faits.ville_offre or ""
        if not relocation.lieux:
            return _Fait(True, "Tes Attentes : relocation ouverte, partout.")
        if lieu := next((lieu for lieu in relocation.lieux if _nomme(ou, lieu)), None):
            return _Fait(True, f"Tes Attentes : relocation ouverte à {lieu}.")
    if ou_y_habiter and faits.ville and _nomme(question, faits.ville):
        return _Fait(True, f"Ton Profil : tu habites {faits.ville}.", source="profil")
    if relocation is None:
        raise _SansBase(_a_completer("situation.relocation"))
    if relocation.ouverte:
        raise _SansBase(_a_completer("situation.relocation.lieux"))
    if ou_y_habiter:
        raise _SansBase(MESSAGE_FORMULATION)
    return _Fait(False, "Tes Attentes : pas de relocation.")


_MODES: dict[Teletravail, re.Pattern[str]] = {
    "sur_site": re.compile(
        r"\b(?:on-?site|in[- ]office|in[- ]person|sur site|sur place|presentiel|au bureau)\b"
    ),
    "hybride": re.compile(r"\bhybrid\w*\b"),
    "full_remote": re.compile(
        r"\b(?:full(?:y)?[- ]remote|remote|100 ?% (?:remote|teletravail)|"
        r"teletravail (?:complet|total))\b"
    ),
}


def _modes_nommes(texte: str) -> list[Teletravail]:
    normalise = normaliser_pour_comparaison(texte)
    return [mode for mode, motif in _MODES.items() if motif.search(normalise)]


def _teletravail(question: str, options: Sequence[str] | None, faits: Faits) -> _Fait:
    souhaite = faits.situation.teletravail
    if souhaite is None:
        raise _SansBase(_a_completer("situation.teletravail"))
    justification = f"Tes Attentes : rythme souhaité, {libelle(souhaite)}."
    if options is not None and not _a_des_oui_non(options):
        if not _PREFERENCE.search(normaliser_pour_comparaison(question)):
            raise _SansBase(MESSAGE_FORMULATION)
        return _Fait(
            libelle(souhaite), justification, reconnait=lambda o: _modes_nommes(o) == [souhaite]
        )
    nommes = _modes_nommes(question)
    if nommes == [souhaite]:
        return _Fait(True, justification)
    if nommes:  # un souhait n'est pas un refus des autres rythmes
        raise _SansBase(MESSAGE_FORMULATION)
    if options is None:
        return _Fait(libelle(souhaite), justification)
    raise _SansBase(MESSAGE_FORMULATION)


_IMMEDIATE = re.compile(r"\b(?:immediat\w*|asap|as soon as possible|des que possible|right away)\b")


def _disponibilite(question: str, options: Sequence[str] | None, faits: Faits) -> _Fait:
    dite = faits.disponibilite.strip()
    justification = f"Tes Attentes : disponibilité, {dite.lower()}."
    immediate = _IMMEDIATE.search(normaliser_pour_comparaison(dite)) is not None
    if options is not None and _a_des_oui_non(options):
        demandee = _IMMEDIATE.search(normaliser_pour_comparaison(question)) is not None
        if immediate and demandee:
            return _Fait(True, justification)
        raise _SansBase(MESSAGE_FORMULATION)

    def reconnait(option: str) -> bool:
        normalisee = normaliser_pour_comparaison(option).strip()
        if immediate:
            return _IMMEDIATE.search(normalisee) is not None
        return normalisee == normaliser_pour_comparaison(dite)

    return _Fait(dite, justification, reconnait=reconnait)


_NOMS_DES_SOURCES = {
    "linkedin": ("LinkedIn", r"\blinked ?in\b"),
    "indeed": ("Indeed", r"\bindeed\b"),
    "hellowork": ("HelloWork", r"\bhello ?work\b"),
    "wttj": ("Welcome to the Jungle", r"\b(?:welcome to the jungle|wttj)\b"),
    "francetravail": ("France Travail", r"\b(?:france travail|pole emploi)\b"),
}
_SITE_CARRIERE = (
    "site carrière de l'entreprise",
    r"\b(?:(?:company|corporate|career|careers|our) (?:web)?(?:site|page)|"
    r"site (?:carrieres?|de l'entreprise|internet|web)|notre site)\b",
)
_SOURCES_SANS_NOM = frozenset({SOURCE_MANUELLE, SOURCE_INCONNUE})


def _connu_par(faits: Faits) -> _Fait:
    source = (faits.source or "").strip().lower()
    if not source or source in _SOURCES_SANS_NOM:
        raise _SansBase("À toi de voir : la Source de l'Offre n'est pas connue.")
    # Toute autre Source est un ATS ou le site d'une entreprise.
    nom, motif = _NOMS_DES_SOURCES.get(source, _SITE_CARRIERE)

    def reconnait(option: str) -> bool:
        return re.search(motif, normaliser_pour_comparaison(option)) is not None

    return _Fait(nom, f"L'Offre a été connue par : {nom}.", "offre", reconnait=reconnait)


# --- du fait à l'option -------------------------------------------------------

_OUI = re.compile(r"^(?:yes|oui)\b")
_NON = re.compile(r"^(?:no|non)\b")
_SEUL = re.compile(r"^(?:yes|oui|no|non)\W*$")
_ANGLAIS = re.compile(r"^(?:are|do|does|will|would|can|could|have|is|when|how|where|what)\b")


def _a_des_oui_non(options: Sequence[str]) -> bool:
    normalisees = [normaliser_pour_comparaison(o).strip() for o in options]
    return any(_OUI.match(o) for o in normalisees) and any(_NON.match(o) for o in normalisees)


def _option(fait: _Fait, question: str, options: Sequence[str] | None) -> tuple[str, str | None]:
    """L'option qui dit le fait, et le doute qu'elle laisse. Une seule doit convenir."""
    if options is None:
        if isinstance(fait.valeur, str):
            return fait.valeur, _OPTIONS_NON_LUES
        anglais = detecter_langue(question) == "en" or _ANGLAIS.match(question.lower())
        oui, non = ("Yes", "No") if anglais else ("Oui", "Non")
        return (oui if fait.valeur else non), _OPTIONS_NON_LUES
    oui_ou_non = _OUI if fait.valeur else _NON
    reconnait = fait.reconnait or (
        lambda o: oui_ou_non.match(normaliser_pour_comparaison(o).strip()) is not None
    )
    retenues = [o for o in options if reconnait(o)]
    if len(retenues) != 1:
        raise _SansBase(MESSAGE_OPTIONS)
    option = retenues[0]
    precisee = isinstance(fait.valeur, bool) and not _SEUL.match(
        normaliser_pour_comparaison(option).strip()
    )
    return (
        option,
        "L'option ajoute une précision : relis-la avant de la choisir." if precisee else None,
    )
