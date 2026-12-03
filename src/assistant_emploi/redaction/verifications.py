"""Les contrôles bloquants du texte écrit par l'agent, en code pur."""

import re
from dataclasses import dataclass

from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.redaction.coherence import similarite
from assistant_emploi.redaction.compilation import (
    ResultatCompilation,
    compiler_documents,
    tex_disponible,
)
from assistant_emploi.redaction.config import ConfigVerification
from assistant_emploi.redaction.langue import detecter_langue
from assistant_emploi.redaction.latex import analyser_source, texte_brut
from assistant_emploi.redaction.modeles import EntreeVerification
from assistant_emploi.redaction.rapport import (
    Controle,
    Detail,
    Document,
    IdControle,
    RapportVerification,
    Statut,
)
from assistant_emploi.redaction.termes import termes_presents

MACROS_LETTRE = frozenset(
    {"motivation", "entreprise", "poste", "recruteur", "formuleappel", "dateenvoi"}
)
MACROS_LETTRE_JUSTIFIEES = frozenset({"accroche", "valeur", "conclusion"})
MACROS_CV = frozenset({"jobtitle", "cvaccroche", "contentfile"})
OBLIGATOIRES_LETTRE = frozenset({"motivation", "entreprise", "poste"})
OBLIGATOIRES_CV = frozenset({"jobtitle", "cvaccroche"})
_INPUT_FINAL = re.compile(r"\\input\{[^{}]+\}")


def verifier_redaction(
    entree: EntreeVerification, config: ConfigVerification | None = None
) -> RapportVerification:
    config = config or ConfigVerification()
    textes = _textes_agent(entree)
    compilation = _compiler(entree, config)
    return RapportVerification(
        controles=[
            _compilation(compilation),
            _une_page(compilation),
            _macros_autorisees(entree),
            _fiches_citees(entree),
            _termes_interdits(entree, textes),
            _entreprise_poste(entree, textes, config),
            _langue(entree, textes),
            _longueur_motivation(textes, config),
            _tirets(textes),
            _listes(textes),
        ]
    )


@dataclass(frozen=True)
class TexteAgent:
    document: Document
    macro: str
    valeur: str


def _textes_agent(entree: EntreeVerification) -> list[TexteAgent]:
    """Les valeurs de macros écrites par l'agent : seules cibles des contrôles de style."""
    return [
        TexteAgent(document, macro.nom, macro.valeur)
        for document, source in (("lettre", entree.lettre_tex), ("cv", entree.cv_tex))
        for macro in analyser_source(source).macros
    ]


_TIRET = re.compile(r"—|-{3,}|–|--")


def _est_un_intervalle(texte: str, tiret: re.Match[str]) -> bool:
    if tiret.group() not in ("--", "–"):
        return False
    return bool(re.search(r"\d\s*$", texte[: tiret.start()])) and bool(
        re.match(r"\s*\d", texte[tiret.end() :])
    )


def _tirets(textes: list[TexteAgent]) -> Controle:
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
                    document=texte.document,
                    macro=texte.macro,
                    extrait=_contexte(texte.valeur, trouve.start()),
                )
            )
    return _controle(IdControle.TIRETS, details)


def _contexte(texte: str, position: int) -> str:
    return " ".join(texte[max(position - 25, 0) : position + 25].split())


def _controle(identifiant: IdControle, details: list[Detail]) -> Controle:
    return Controle(id=identifiant, statut=Statut.ECHEC if details else Statut.OK, details=details)


def _macros_autorisees(entree: EntreeVerification) -> Controle:
    details: list[Detail] = []
    for document, source, obligatoires, autorisees in (
        (
            "lettre",
            entree.lettre_tex,
            OBLIGATOIRES_LETTRE,
            MACROS_LETTRE | MACROS_LETTRE_JUSTIFIEES,
        ),
        ("cv", entree.cv_tex, OBLIGATOIRES_CV, MACROS_CV),
    ):
        analyse = analyser_source(source)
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
    return _controle(IdControle.MACROS_AUTORISEES, details)


def _justifiee(entree: EntreeVerification, macro: str) -> bool:
    if macro == "conclusion" and entree.offre.contrat not in (None, "cdi"):
        return True
    return bool(entree.justifications.get(macro, "").strip())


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


def _interdite(document: Document, nom: str) -> Detail:
    return Detail(
        code="macro_interdite",
        message=f"La macro \\{nom} ne fait pas partie de celles que l'agent peut définir.",
        document=document,
        macro=nom,
    )


_ENVIRONNEMENT_LISTE = re.compile(r"\\begin\{(itemize|enumerate)\}")
_PUCE = re.compile(r"^\s*[-•*]", re.MULTILINE)


def _listes(textes: list[TexteAgent]) -> Controle:
    details = []
    for texte in textes:
        for trouve in _ENVIRONNEMENT_LISTE.finditer(texte.valeur):
            details.append(
                Detail(
                    code="environnement_de_liste",
                    message=f"Environnement {trouve.group(1)} interdit : écrire en prose.",
                    document=texte.document,
                    macro=texte.macro,
                    extrait=_contexte(texte.valeur, trouve.start()),
                )
            )
        for trouve in _PUCE.finditer(texte.valeur):
            details.append(
                Detail(
                    code="puce",
                    message="Ligne qui commence par une puce (-, • ou *) : écrire en prose.",
                    document=texte.document,
                    macro=texte.macro,
                    extrait=_contexte(texte.valeur, trouve.end()),
                )
            )
    return _controle(IdControle.LISTES, details)


def _termes_interdits(entree: EntreeVerification, textes: list[TexteAgent]) -> Controle:
    details = []
    for texte in textes:
        for terme in termes_presents(entree.termes_interdits, texte_brut(texte.valeur)):
            details.append(
                Detail(
                    code="terme_interdit",
                    message=f"« {terme} » figure dans la liste « pas d'expérience ».",
                    document=texte.document,
                    macro=texte.macro,
                    extrait=terme,
                )
            )
    return _controle(IdControle.TERMES_INTERDITS, details)


def _fiches_citees(entree: EntreeVerification) -> Controle:
    details = []
    for citation in entree.citations:
        fiche = entree.fiches.get(citation.fiche_id)
        if fiche is None:
            details.append(
                Detail(
                    code="fiche_inconnue",
                    message=f"La Fiche projet « {citation.fiche_id} » n'existe pas.",
                    extrait=citation.fiche_id,
                )
            )
        elif citations_introuvables([citation.passage], fiche):
            details.append(
                Detail(
                    code="passage_introuvable",
                    message=f"Le passage cité ne figure pas mot pour mot dans la Fiche projet "
                    f"« {citation.fiche_id} ».",
                    extrait=citation.passage[:120],
                )
            )
    return _controle(IdControle.FICHES_CITEES, details)


def _entreprise_poste(
    entree: EntreeVerification, textes: list[TexteAgent], config: ConfigVerification
) -> Controle:
    details = []
    for macro, attendu, seuil, code in (
        (
            "entreprise",
            entree.offre.entreprise,
            config.similarite_entreprise,
            "entreprise_incoherente",
        ),
        ("poste", entree.offre.intitule, config.similarite_poste, "poste_incoherent"),
    ):
        ecrit = next((t.valeur for t in textes if (t.document, t.macro) == ("lettre", macro)), None)
        if ecrit is not None and similarite(attendu, ecrit) < seuil:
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
    return _controle(IdControle.ENTREPRISE_POSTE, details)


MACROS_DE_PROSE = frozenset({"motivation", "accroche", "valeur", "conclusion", "cvaccroche"})


def _langue(entree: EntreeVerification, textes: list[TexteAgent]) -> Controle:
    attendue = entree.offre.langue or (
        detecter_langue(entree.offre.texte) if entree.offre.texte else None
    )
    if attendue is None:
        return Controle(
            id=IdControle.LANGUE,
            statut=Statut.NON_EVALUE,
            details=[
                Detail(
                    code="langue_de_l_offre_inconnue",
                    message="La langue de l'Offre n'est ni donnée ni déductible de son texte.",
                )
            ],
        )
    details = []
    for texte in textes:
        if texte.macro not in MACROS_DE_PROSE:
            continue
        trouvee = detecter_langue(texte_brut(texte.valeur))
        if trouvee is not None and trouvee != attendue:
            details.append(
                Detail(
                    code="langue_differente",
                    message=f"Le texte est en {_NOMS_LANGUES[trouvee]}, l'Offre est en "
                    f"{_NOMS_LANGUES[attendue]}.",
                    document=texte.document,
                    macro=texte.macro,
                )
            )
    return _controle(IdControle.LANGUE, details)


_NOMS_LANGUES = {"fr": "français", "en": "anglais"}


def _longueur_motivation(textes: list[TexteAgent], config: ConfigVerification) -> Controle:
    motivation = next(
        (t for t in textes if (t.document, t.macro) == ("lettre", "motivation")), None
    )
    if motivation is None:
        return Controle(id=IdControle.LONGUEUR_MOTIVATION, statut=Statut.NON_EVALUE)
    mots = len(texte_brut(motivation.valeur).split())
    if mots < config.motivation_mots_min:
        code, relation, borne = "motivation_trop_courte", "au moins", config.motivation_mots_min
    elif mots > config.motivation_mots_max:
        code, relation, borne = "motivation_trop_longue", "au plus", config.motivation_mots_max
    else:
        return _controle(IdControle.LONGUEUR_MOTIVATION, [])
    return _controle(
        IdControle.LONGUEUR_MOTIVATION,
        [
            Detail(
                code=code,
                message=f"\\motivation compte {mots} mots : elle doit en avoir {relation} {borne}.",
                document="lettre",
                macro="motivation",
            )
        ],
    )


def _compiler(
    entree: EntreeVerification, config: ConfigVerification
) -> tuple[list[ResultatCompilation], str | None]:
    """Les résultats de compilation, ou la raison pour laquelle on n'a pas compilé."""
    if not config.compiler:
        return [], "La compilation est désactivée."
    if entree.depot is None:
        return [], "Le Dépôt emploi (templates) n'est pas fourni."
    if not tex_disponible():
        return [], "latexmk n'est pas installé."
    sources = {"lettre": entree.lettre_tex, "cv": entree.cv_tex}
    return compiler_documents(entree.depot, sources, config), None


def _non_evalue(identifiant: IdControle, raison: str) -> Controle:
    return Controle(
        id=identifiant,
        statut=Statut.NON_EVALUE,
        details=[Detail(code="non_evalue", message=raison)],
    )


def _compilation(compilation: tuple[list[ResultatCompilation], str | None]) -> Controle:
    resultats, raison = compilation
    if raison:
        return _non_evalue(IdControle.COMPILATION, raison)
    details = [
        Detail(
            code="compilation_echouee",
            message=f"La compilation LaTeX a échoué ({r.document}).",
            document=r.document,
            extrait=r.erreur,
        )
        for r in resultats
        if not r.reussie
    ]
    return _controle(IdControle.COMPILATION, details)


def _une_page(compilation: tuple[list[ResultatCompilation], str | None]) -> Controle:
    resultats, raison = compilation
    if raison:
        return _non_evalue(IdControle.UNE_PAGE, raison)
    details = [
        Detail(
            code="pages_en_trop",
            message=f"Le document compte {r.pages} pages : il doit tenir sur une page.",
            document=r.document,
        )
        for r in resultats
        if r.reussie and r.pages != 1
    ]
    if not details and not all(r.reussie for r in resultats):
        return _non_evalue(IdControle.UNE_PAGE, "Un document n'a pas compilé.")
    return _controle(IdControle.UNE_PAGE, details)
