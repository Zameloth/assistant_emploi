"""Les vérifications bloquantes du texte écrit par l'agent, en code pur.

Elles ne portent que sur ce que l'agent écrit (valeurs de macros, textes libres), jamais sur les
templates. La compilation n'est pas lancée ici : le service Dépôt compile (ADR 0001) et ses
résultats sont jugés avec les autres vérifications.
"""

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.depot.brouillons import MACROS_CV, MACROS_LETTRE, MACROS_LETTRE_JUSTIFIEES
from assistant_emploi.depot.compilation import ResultatCompilation
from assistant_emploi.depot.fichiers import TemplateLettre
from assistant_emploi.llm.pseudonymes import JETON_RESTANT
from assistant_emploi.redaction.coherence import (
    entreprise_coherente,
    entreprise_de_remplacement,
    similarite,
)
from assistant_emploi.redaction.config import ConfigVerification
from assistant_emploi.redaction.latex import SourceAnalysee, analyser_source, texte_brut
from assistant_emploi.redaction.modeles import EntreeVerification, OffreVisee, TexteLibre
from assistant_emploi.redaction.rapport import (
    Check,
    CheckId,
    CheckStatus,
    Detail,
    Document,
    RapportVerification,
)
from assistant_emploi.redaction.termes import occurrences_de_termes
from assistant_emploi.texte import NOMS_DE_LANGUE, Langue, detecter_langue

OBLIGATOIRES_LETTRE = frozenset({"motivation", "entreprise", "poste"})
OBLIGATOIRES_CV = frozenset({"jobtitle", "cvaccroche"})
MACROS_DE_PROSE = frozenset({"motivation", "accroche", "valeur", "conclusion", "cvaccroche"})

_INPUT_FINAL = re.compile(r"\\input\{[^{}]+\}")
_TIRET = re.compile(r"—|-{3,}|–|--")
_ENVIRONNEMENT_LISTE = re.compile(r"\\begin\{(itemize|enumerate)\}")
_PUCE = re.compile(r"^\s*(?:-(?!-)|•|\*)", re.MULTILINE)
"""Une puce ; `--` et `---` ouvrant une ligne sont des tirets, signalés par `tirets`."""


@dataclass(frozen=True)
class TexteAgent:
    """Un texte écrit par l'agent : la valeur d'une macro, ou un texte libre (`macro` vide)."""

    document: Document
    valeur: str
    macro: str | None = None
    texte_libre: str | None = None

    @property
    def prose(self) -> bool:
        return self.macro is None or self.macro in MACROS_DE_PROSE

    @property
    def emplacement(self) -> str:
        """`lettre/motivation`, `cv/cvaccroche`, `texte_libre/<nom>` : l'adresse du texte."""
        return f"{self.document}/{self.macro or self.texte_libre}"

    @property
    def lisible(self) -> str:
        """Le texte tel qu'on le lit : sans LaTeX pour une macro, tel quel pour un texte libre."""
        return texte_brut(self.valeur) if self.macro is not None else self.valeur.strip()

    def localisation(self) -> dict[str, Document | str | None]:
        return {"document": self.document, "macro": self.macro, "texte_libre": self.texte_libre}


def verifier_redaction(
    entree: EntreeVerification, config: ConfigVerification | None = None
) -> RapportVerification:
    config = config or ConfigVerification()
    analyses = {document: analyser_source(source) for document, source in entree.sources().items()}
    textes = textes_agent(analyses, entree.textes_libres)
    termes_interdits, avertissements_termes = _termes_interdits(entree, textes)
    return RapportVerification(
        avertissements=[*_avertissements(entree), *avertissements_termes],
        checks=[
            _compilation(entree.compilations),
            _une_page(entree.compilations),
            _macros_autorisees(entree, analyses),
            _fiches_citees(entree),
            termes_interdits,
            _entreprise_poste(entree, textes, config),
            _langue(entree, textes),
            _longueur_motivation(textes, config),
            _tirets(textes),
            _listes(textes),
            _conclusion(entree, analyses),
            _jetons(textes),
        ],
    )


CHECKS_D_UNE_REPONSE = (
    CheckId.TERMES_INTERDITS,
    CheckId.LANGUE,
    CheckId.TIRETS,
    CheckId.LISTES,
    CheckId.LONGUEUR_REPONSE,
    CheckId.JETONS,
)
"""Les vérifications déterministes d'une Réponse, dans l'ordre du rapport."""


def verifier_texte_libre(
    texte: TexteLibre,
    *,
    offre: OffreVisee,
    termes_interdits: Sequence[str],
    limite: int | None = None,
) -> RapportVerification:
    """Les vérifications d'un texte libre seul (une Réponse, la lettre longue), sans LaTeX ni
    compilation : la liste « pas d'expérience », la langue de l'Offre, les interdits
    stylistiques (tirets, listes) et la limite de caractères du champ."""
    entree = EntreeVerification(
        offre=offre,
        lettre_tex="",
        cv_tex="",
        textes_libres=[texte],
        termes_interdits=list(termes_interdits),
    )
    textes = textes_agent({}, [texte])
    check_termes, avertissements = _termes_interdits(entree, textes)
    return RapportVerification(
        avertissements=avertissements,
        checks=[
            check_termes,
            _langue(entree, textes),
            _tirets(textes),
            _listes(textes),
            _longueur_reponse(texte, limite),
            _jetons(textes),
        ],
    )


def _longueur_reponse(texte: TexteLibre, limite: int | None) -> Check:
    caracteres = len(texte.texte)
    if limite is None or caracteres <= limite:
        return _check(CheckId.LONGUEUR_REPONSE, [])
    return _check(
        CheckId.LONGUEUR_REPONSE,
        [
            Detail(
                code="limite_depassee",
                message=f"La Réponse fait {caracteres} caractères : la limite du champ est de "
                f"{limite}.",
                document="texte_libre",
                texte_libre=texte.nom,
            )
        ],
    )


def textes_agent(
    analyses: Mapping[Document, SourceAnalysee], textes_libres: Sequence[TexteLibre]
) -> list[TexteAgent]:
    """Les textes écrits par l'agent : les valeurs de macros, dans l'ordre des sources, puis
    les textes libres. Repris par la Passe de vérification."""
    macros = [
        TexteAgent(document, macro.valeur, macro=macro.nom)
        for document, analyse in analyses.items()
        for macro in analyse.macros
    ]
    libres = [TexteAgent("texte_libre", t.texte, texte_libre=t.nom) for t in textes_libres]
    return macros + libres


def _check(identifiant: CheckId, details: list[Detail]) -> Check:
    status = CheckStatus.ECHEC if details else CheckStatus.OK
    return Check(id=identifiant, status=status, details=details)


def _non_evalue(identifiant: CheckId, code: str, raison: str) -> Check:
    return Check(
        id=identifiant,
        status=CheckStatus.NON_EVALUE,
        details=[Detail(code=code, message=raison)],
    )


def _contexte(texte: str, position: int) -> str:
    return " ".join(texte[max(position - 25, 0) : position + 25].split())


# --- compilation ---------------------------------------------------------------------------


def _compilation(compilations: list[ResultatCompilation] | None) -> Check:
    if compilations is None:
        return _non_evalue(
            CheckId.COMPILATION, "compilation_absente", "Aucun résultat de compilation fourni."
        )
    return _check(
        CheckId.COMPILATION,
        [
            Detail(
                code="compilation_echouee",
                message=f"La compilation LaTeX a échoué ({r.document}).",
                document=r.document,
                extrait=r.erreur,
            )
            for r in compilations
            if not r.reussie
        ],
    )


def _une_page(compilations: list[ResultatCompilation] | None) -> Check:
    if compilations is None:
        return _non_evalue(
            CheckId.UNE_PAGE, "compilation_absente", "Aucun résultat de compilation fourni."
        )
    details = [
        Detail(
            code="pages_en_trop",
            message=f"Le document compte {r.pages} pages : il doit tenir sur une page.",
            document=r.document,
        )
        for r in compilations
        if r.reussie and r.pages != 1
    ]
    if not details and not all(r.reussie for r in compilations):
        return _non_evalue(CheckId.UNE_PAGE, "document_non_compile", "Un document n'a pas compilé.")
    return _check(CheckId.UNE_PAGE, details)


# --- macros --------------------------------------------------------------------------------


def _macros_autorisees(
    entree: EntreeVerification, analyses: dict[Document, SourceAnalysee]
) -> Check:
    details: list[Detail] = []
    reglages = {
        "lettre": (OBLIGATOIRES_LETTRE, MACROS_LETTRE | MACROS_LETTRE_JUSTIFIEES),
        "cv": (OBLIGATOIRES_CV, MACROS_CV),
    }
    for document, analyse in analyses.items():
        obligatoires, autorisees = reglages[document]
        definies = {m.nom for m in analyse.macros}
        for macro in analyse.macros:
            if macro.nom not in autorisees:
                details.append(_interdite(document, macro.nom))
            elif macro.nom in MACROS_LETTRE_JUSTIFIEES and not _justifiee(entree, macro.nom):
                details.append(_non_justifiee(document, macro.nom))
        details.extend(_absente(document, nom) for nom in sorted(obligatoires - definies))
        if analyse.reste and not _INPUT_FINAL.fullmatch(analyse.reste):
            details.append(
                Detail(
                    code="contenu_hors_macro",
                    message="Le fichier ne doit contenir que des définitions de macros "
                    "puis un seul \\input.",
                    document=document,
                    extrait=analyse.reste[:80],
                )
            )
    return _check(CheckId.MACROS_AUTORISEES, details)


def _hors_cdi(entree: EntreeVerification) -> bool:
    return entree.offre.contrat not in (None, "cdi")


def _ecart_de_langue(entree: EntreeVerification) -> tuple[TemplateLettre, Langue] | None:
    """Le template retenu et la langue de l'Offre, quand ils diffèrent."""
    template = entree.template_lettre
    attendue = _langue_attendue(entree)
    if template is None or attendue is None or template.langue == attendue:
        return None
    return template, attendue


def _justifiee(entree: EntreeVerification, macro: str) -> bool:
    """Une surcharge est justifiée par l'agent, par l'utilisateur qui l'a acceptée en Relecture, ou
    d'office par la situation.

    Hors CDI, `\\conclusion` doit être adaptée. Quand la lettre n'est pas dans la langue du
    template, ses textes par défaut (`\\accroche`, `\\valeur`, `\\conclusion`) doivent être
    réécrits dans celle de l'Offre.
    """
    if macro == "conclusion" and _hors_cdi(entree):
        return True
    if _ecart_de_langue(entree) is not None:
        return True
    if entree.decisions_surcharges.get(macro) == "acceptee":
        return True
    return bool(entree.justifications.get(macro, "").strip())


def _interdite(document: Document, nom: str) -> Detail:
    return Detail(
        code="macro_interdite",
        message=f"La macro \\{nom} ne fait pas partie de celles que l'agent peut définir.",
        document=document,
        macro=nom,
    )


def _non_justifiee(document: Document, nom: str) -> Detail:
    return Detail(
        code="justification_manquante",
        message=f"La macro \\{nom} est surchargée sans justification.",
        document=document,
        macro=nom,
    )


def _absente(document: Document, nom: str) -> Detail:
    return Detail(
        code="macro_obligatoire_absente",
        message=f"La macro \\{nom} doit être définie.",
        document=document,
        macro=nom,
    )


# --- Fiches projet et liste « pas d'expérience » -----------------------------------------


def constat_de_citation(
    fiche_id: str, passage: str, sources: Mapping[str, str]
) -> tuple[str, str] | None:
    """Le constat sur un passage cité, ou `None` s'il se retrouve mot pour mot dans sa
    source : `fiche_inconnue` ou `passage_introuvable`, avec un message. Partagé par les
    vérifications déterministes et la Passe de vérification."""
    source = sources.get(fiche_id)
    if source is None:
        return "fiche_inconnue", f"La Fiche projet « {fiche_id} » n'existe pas."
    if citations_introuvables([passage], source):
        return (
            "passage_introuvable",
            f"Le passage cité ne figure pas mot pour mot dans la Fiche projet « {fiche_id} ».",
        )
    return None


def _fiches_citees(entree: EntreeVerification) -> Check:
    fiches = {fiche.id: fiche.texte for fiche in entree.fiches}
    details = []
    for citation in entree.citations:
        if constat := constat_de_citation(citation.fiche_id, citation.passage, fiches):
            code, message = constat
            details.append(
                Detail(
                    code=code,
                    message=message,
                    fiche_id=citation.fiche_id,
                    passage=citation.passage,
                )
            )
    return _check(CheckId.FICHES_CITEES, details)


def _cle_de_negation(texte: TexteAgent, rang: int) -> str:
    """L'identité d'une négation tolérée : l'emplacement, le texte entier et le rang de
    l'occurrence. Tout changement du texte donne une autre clé, donc exige un nouveau geste."""
    empreinte = hashlib.sha256(f"{texte.emplacement}\n{texte.valeur}\n{rang}".encode())
    return empreinte.hexdigest()[:12]


def _termes_interdits(
    entree: EntreeVerification, textes: list[TexteAgent]
) -> tuple[Check, list[Detail]]:
    """Le check `termes_interdits` et ses avertissements `terme_en_negation`.

    Toute occurrence affirmative d'un terme de la liste fait échouer le check ; une occurrence
    niée dans sa proposition (règle dans `occurrences_de_termes`) est un avertissement non
    bloquant. Un terme nié une fois et affirmé une autre fois échoue, et avertit aussi.
    """
    if not entree.termes_interdits:
        return (
            _non_evalue(
                CheckId.TERMES_INTERDITS,
                "liste_vide",
                "La liste « pas d'expérience » est vide : section introuvable dans le CLAUDE.md ?",
            ),
            [],
        )
    details = []
    avertissements = []
    for texte in textes:
        for occurrence in occurrences_de_termes(entree.termes_interdits, texte_brut(texte.valeur)):
            terme = occurrence.terme
            if occurrence.nie:
                avertissements.append(
                    Detail(
                        code="terme_en_negation",
                        message=f"« {terme} » figure dans la liste « pas d'expérience », "
                        "mais dans une négation : à relire.",
                        extrait=occurrence.phrase,
                        cle=_cle_de_negation(texte, occurrence.rang),
                        **texte.localisation(),
                    )
                )
            else:
                details.append(
                    Detail(
                        code="terme_interdit",
                        message=f"« {terme} » figure dans la liste « pas d'expérience ».",
                        extrait=terme,
                        **texte.localisation(),
                    )
                )
    return _check(CheckId.TERMES_INTERDITS, details), avertissements


# --- Offre : entreprise, poste, langue, longueur ----------------------------------------------


def _entreprise_poste(
    entree: EntreeVerification, textes: list[TexteAgent], config: ConfigVerification
) -> Check:
    details = []
    for macro, attendu, code in (
        ("entreprise", entree.offre.entreprise, "entreprise_incoherente"),
        ("poste", entree.offre.intitule, "poste_incoherent"),
    ):
        ecrit = next((t.valeur for t in textes if (t.document, t.macro) == ("lettre", macro)), None)
        if ecrit is None:
            continue
        if macro == "entreprise" and not attendu.strip():
            # L'Offre n'a pas d'entreprise connue (France Travail) : un nom n'a rien à contredire
            # (l'utilisateur le relit), mais une valeur de remplacement n'est pas un nom.
            coherent = not entreprise_de_remplacement(ecrit)
        elif macro == "entreprise":
            coherent = entreprise_coherente(attendu, ecrit)
        else:
            coherent = similarite(attendu, ecrit) >= config.similarite_poste
        if not coherent:
            details.append(
                Detail(
                    code=code,
                    message=f"\\{macro} « {texte_brut(ecrit)} » ne correspond pas à l'Offre "
                    f"(« {attendu} »).",
                    document="lettre",
                    macro=macro,
                    extrait=texte_brut(ecrit),
                )
            )
    return _check(CheckId.ENTREPRISE_POSTE, details)


def _langue_attendue(entree: EntreeVerification) -> Langue | None:
    return entree.offre.langue or (
        detecter_langue(entree.offre.texte) if entree.offre.texte else None
    )


def _langue(entree: EntreeVerification, textes: list[TexteAgent]) -> Check:
    attendue = _langue_attendue(entree)
    if attendue is None:
        return _non_evalue(
            CheckId.LANGUE,
            "langue_de_l_offre_inconnue",
            "La langue de l'Offre n'est ni donnée ni déductible de son texte.",
        )
    details = []
    for texte in textes:
        if not texte.prose:
            continue
        trouvee = detecter_langue(texte_brut(texte.valeur))
        if trouvee is not None and trouvee != attendue:
            details.append(
                Detail(
                    code="langue_differente",
                    message=f"Le texte est en {NOMS_DE_LANGUE[trouvee]}, l'Offre est en "
                    f"{NOMS_DE_LANGUE[attendue]}.",
                    **texte.localisation(),
                )
            )
    return _check(CheckId.LANGUE, details)


def _longueur_motivation(textes: list[TexteAgent], config: ConfigVerification) -> Check:
    motivation = next(
        (t for t in textes if (t.document, t.macro) == ("lettre", "motivation")), None
    )
    if motivation is None:
        return Check(id=CheckId.LONGUEUR_MOTIVATION, status=CheckStatus.NON_EVALUE)
    mots = len(texte_brut(motivation.valeur).split())
    if mots < config.motivation_mots_min:
        code, relation, borne = "motivation_trop_courte", "au moins", config.motivation_mots_min
    elif mots > config.motivation_mots_max:
        code, relation, borne = "motivation_trop_longue", "au plus", config.motivation_mots_max
    else:
        return _check(CheckId.LONGUEUR_MOTIVATION, [])
    message = f"\\motivation compte {mots} mots : elle doit en avoir {relation} {borne}."
    return _check(
        CheckId.LONGUEUR_MOTIVATION,
        [Detail(code=code, message=message, document="lettre", macro="motivation")],
    )


# --- style ---------------------------------------------------------------------------------


def _est_un_intervalle(texte: str, tiret: re.Match[str]) -> bool:
    if tiret.group() not in ("--", "–"):
        return False
    return bool(re.search(r"\d\s*$", texte[: tiret.start()])) and bool(
        re.match(r"\s*\d", texte[tiret.end() :])
    )


def _tirets(textes: list[TexteAgent]) -> Check:
    details = []
    for texte in textes:
        for trouve in _TIRET.finditer(texte.valeur):
            if _est_un_intervalle(texte.valeur, trouve):
                continue
            details.append(
                Detail(
                    code="tiret_d_incise",
                    message=f"Tiret d'incise « {trouve.group()} » : réécrire la phrase "
                    "(seuls les intervalles comme 2024--2026 sont admis).",
                    extrait=_contexte(texte.valeur, trouve.start()),
                    **texte.localisation(),
                )
            )
    return _check(CheckId.TIRETS, details)


def _jetons(textes: list[TexteAgent]) -> Check:
    details = [
        Detail(
            code="jeton_restant",
            message=f"Jeton « {trouve.group()} » resté dans le texte : le remplacer par la "
            "vraie valeur, ou réécrire la phrase.",
            extrait=trouve.group(),
            **texte.localisation(),
        )
        for texte in textes
        for trouve in JETON_RESTANT.finditer(texte.valeur)
    ]
    return _check(CheckId.JETONS, details)


def _listes(textes: list[TexteAgent]) -> Check:
    details = []
    for texte in textes:
        for trouve in _ENVIRONNEMENT_LISTE.finditer(texte.valeur):
            details.append(
                Detail(
                    code="environnement_de_liste",
                    message=f"Environnement {trouve.group(1)} interdit : écrire en prose.",
                    extrait=_contexte(texte.valeur, trouve.start()),
                    **texte.localisation(),
                )
            )
        for trouve in _PUCE.finditer(texte.valeur):
            details.append(
                Detail(
                    code="puce",
                    message="Ligne qui commence par une puce (-, • ou *) : écrire en prose.",
                    extrait=_contexte(texte.valeur, trouve.end()),
                    **texte.localisation(),
                )
            )
    return _check(CheckId.LISTES, details)


# --- \conclusion hors CDI et template de lettre --------------------------------------------


def _conclusion(entree: EntreeVerification, analyses: dict[Document, SourceAnalysee]) -> Check:
    """Hors CDI, `\\conclusion` est surchargée d'office (#8) ; une surcharge n'a d'effet que
    si le template retenu lit `\\conclusion` (le repli `template.tex` du Dépôt ne la lit pas)."""
    surchargee = any(m.nom == "conclusion" for m in analyses["lettre"].macros)
    details = []
    if _hors_cdi(entree) and not surchargee:
        details.append(
            Detail(
                code="conclusion_non_adaptee",
                message=f"Le contrat est un {entree.offre.contrat} : \\conclusion doit être "
                "surchargée pour l'adapter.",
                document="lettre",
                macro="conclusion",
            )
        )
    template = entree.template_lettre
    if surchargee and template is not None and not template.lit_conclusion:
        details.append(
            Detail(
                code="template_sans_conclusion",
                message=f"Le template {template.nom} ne lit pas \\conclusion : la surcharge "
                "n'apparaît pas dans la lettre.",
                document="lettre",
                macro="conclusion",
            )
        )
    return _check(CheckId.CONCLUSION, details)


def _avertissements(entree: EntreeVerification) -> list[Detail]:
    ecart = _ecart_de_langue(entree)
    if ecart is None:
        return []
    template, attendue = ecart
    return [
        Detail(
            code="template_d_une_autre_langue",
            message=f"La lettre est en {NOMS_DE_LANGUE[attendue]}, mais le template "
            f"{template.nom} est en {NOMS_DE_LANGUE[template.langue]} : ses textes fixes "
            "(objet, formule de politesse) restent dans cette langue.",
            document="lettre",
        )
    ]
