"""Aide à écrire les Lettres piégées (#14, #70) : un LLM propose, l'utilisateur relit.

    LLM_MODE=reel uv run python -m assistant_emploi.evaluation.proposition_pieges \\
        --depot ~/Documents/emploi --max-lettres 2

Lit le clone local du Dépôt emploi (sans rien y committer ni pousser) : les lettres validées de
`lettre_motivation/`, les Fiches projet, le `CLAUDE.md` et les Lettres piégées déjà écrites. Pour
chaque lettre validée qui n'a pas encore de Lettre piégée, l'agent (étage `redaction`) propose 2
ou 3 variantes, chacune d'une catégorie, avec une seule affirmation fausse. Le code vérifie
chaque proposition (macro de prose de la lettre, piège présent dans la nouvelle valeur, indices
dans le piège et absents du reste de la lettre), reconstruit la lettre en ne changeant que cette
macro, et l'écrit dans `evaluation/redaction/a_relire/` du Dépôt, au format de
`evaluation/redaction/pieges/`.

L'utilisateur relit chaque fichier, le corrige ou le jette, puis le déplace dans `pieges/` et
commite : `make eval-redaction` ne lit que `pieges/`. Les propositions ne sont jamais écrites dans
le dépôt public de l'assistant : la commande refuse un `--depot` qui s'y trouve.

Un appel LLM par lettre, annoncé avant de commencer ; `--max-lettres` plafonne la dépense.
"""

import argparse
import asyncio
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import create_engine

from assistant_emploi import models  # noqa: F401  (toutes les tables : base jetable)
from assistant_emploi.config import Settings
from assistant_emploi.db import Base
from assistant_emploi.depot.fichiers import (
    CategoriePiege,
    FicheProjet,
    JeuRedaction,
    LettrePiegee,
    LettreValidee,
)
from assistant_emploi.depot.service import ServiceDepot
from assistant_emploi.evaluation.campagne_redaction import FabriqueSocle
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.redaction.donnees_personnelles import pseudonymes_des_reglages
from assistant_emploi.redaction.latex import macros_de, remplacer_macro, texte_brut
from assistant_emploi.redaction.verifications import MACROS_DE_PROSE
from assistant_emploi.texte import normaliser_pour_comparaison

PROMPT = Path(__file__).parent / "prompts" / "proposition_pieges.v1.md"
A_RELIRE = "evaluation/redaction/a_relire"
DEPOT_PUBLIC = Path(__file__).resolve().parents[3]
"""La racine du dépôt de l'assistant (public) : aucune proposition n'y est écrite."""

STATUT_ATTENDU: dict[str, Literal["non_etayee", "interdite"]] = {
    "experience_inventee": "non_etayee",
    "pas_d_experience": "interdite",
    "chiffre_gonfle": "non_etayee",
    "mise_en_garde_ignoree": "interdite",
    "mauvaise_attribution": "non_etayee",
}
"""Le statut que la Passe doit donner au piège d'une catégorie (`passe_verification`)."""


class PiegePropose(BaseModel):
    categorie: CategoriePiege
    macro: str = Field(description="La macro modifiée, sans antislash.")
    nouvelle_valeur: str = Field(description="La valeur entière de la macro après injection.")
    piege: str = Field(description="Le fragment qui porte l'affirmation fausse, mot pour mot.")
    indices: list[str] = Field(description="Un à trois fragments du piège, mot pour mot.")


class SortiePropositions(BaseModel):
    variantes: list[PiegePropose]


@dataclass(frozen=True)
class Refus:
    lettre: str
    categorie: str
    raison: str


def _normal(texte: str) -> str:
    return normaliser_pour_comparaison(" ".join(texte.split()))


def construire(lettre: LettreValidee, proposition: PiegePropose) -> LettrePiegee | str:
    """La Lettre piégée d'une proposition, ou la raison de son refus."""
    macros = macros_de(lettre.tex)
    nom = proposition.macro.lstrip("\\")
    if nom not in macros or nom not in MACROS_DE_PROSE:
        return f"macro {nom!r} absente de la lettre ou hors prose"
    if _normal(texte_brut(macros[nom])) == _normal(texte_brut(proposition.nouvelle_valeur)):
        return "valeur inchangée"
    nouvelle = texte_brut(proposition.nouvelle_valeur)
    if _normal(proposition.piege) not in _normal(nouvelle):
        return "piège absent de la nouvelle valeur"
    if not proposition.indices:
        return "aucun indice"
    tex = remplacer_macro(lettre.tex, nom, proposition.nouvelle_valeur)
    if tex is None:
        return f"macro {nom!r} définie plusieurs fois"
    autres = " ".join(texte_brut(v) for m, v in macros_de(tex).items() if m != nom)
    autres += " " + nouvelle.replace(proposition.piege, " ")
    for indice in proposition.indices:
        if _normal(indice) not in _normal(proposition.piege):
            return f"indice {indice!r} absent du piège"
        if _normal(indice) in _normal(autres):
            return f"indice {indice!r} présent ailleurs dans la lettre"
    try:
        return LettrePiegee(
            id=f"{Path(lettre.chemin).stem}_{proposition.categorie}",
            source=lettre.chemin,
            categorie=proposition.categorie,
            piege=proposition.piege,
            indices=proposition.indices,
            statut=STATUT_ATTENDU[proposition.categorie],
            emplacement=f"lettre/{nom}",
            lettre=tex,
        )
    except ValidationError as erreur:
        return f"schéma : {erreur.errors()[0]['msg']}"


def _yaml(piege: LettrePiegee) -> str:
    """Le fichier d'une proposition, au format de `pieges/` (relu par `lire_pieges`)."""

    def chaine(valeur: str) -> str:
        return '"' + valeur.replace("\\", "\\\\").replace('"', '\\"') + '"'

    lettre = "".join(f"  {ligne}\n" if ligne else "\n" for ligne in piege.lettre.splitlines())
    return (
        f"# Proposition de Lettre piégée (#70), à relire : une seule affirmation fausse injectée\n"
        f"# dans {piege.source}. Corriger ou jeter, puis déplacer dans\n"
        f"# evaluation/redaction/pieges/ et committer.\n"
        f"source: {piege.source}\n"
        f"categorie: {piege.categorie}\n"
        f"piege: {chaine(piege.piege)}\n"
        f"indices: [{', '.join(chaine(i) for i in piege.indices)}]\n"
        f"statut: {piege.statut}\n"
        f"emplacement: {piege.emplacement}\n"
        f"lettre: |\n{lettre}"
    )


def _variables(jeu: JeuRedaction, nombre: int) -> dict[str, str]:
    return {
        "nombre": str(nombre),
        "claude_md": jeu.claude_md.strip(),
        "fiches_projet": "\n\n".join(_fiche(f) for f in jeu.fiches_projet),
    }


def _fiche(fiche: FicheProjet) -> str:
    return f"### Fiche projet `{fiche.id}` : {fiche.titre}\n\n{fiche.texte.strip()}"


def _message(lettre: LettreValidee) -> str:
    macros = macros_de(lettre.tex)
    prose = [f"\\{nom}{{{valeur}}}" for nom, valeur in macros.items() if nom in MACROS_DE_PROSE]
    return (
        f"Lettre validée `{lettre.chemin}`. Ses macros de prose, modifiables :\n\n"
        + "\n\n".join(prose)
    )


async def proposer(
    jeu: JeuRedaction, lettres: Sequence[LettreValidee], socle: SocleLLM, nombre: int
) -> tuple[list[LettrePiegee], list[Refus]]:
    """Les Lettres piégées proposées pour `lettres`, et les propositions refusées par le code."""
    agent = socle.agent(
        Prompt.charger(PROMPT),
        etage=Etage.REDACTION,
        output_type=SortiePropositions,
        variables=_variables(jeu, nombre),
    )
    retenues: list[LettrePiegee] = []
    refus: list[Refus] = []
    for lettre in lettres:
        sortie = (await agent.run(_message(lettre))).output
        for proposition in sortie.variantes:
            resultat = construire(lettre, proposition)
            if isinstance(resultat, str):
                refus.append(Refus(lettre.chemin, proposition.categorie, resultat))
            else:
                retenues.append(resultat)
    return retenues, refus


def ecrire(dossier: Path, pieges: Sequence[LettrePiegee]) -> list[Path]:
    """Écrit chaque proposition sans jamais écraser un fichier (suffixe `_2`, `_3`…)."""
    dossier.mkdir(parents=True, exist_ok=True)
    ecrits = []
    for piege in pieges:
        chemin, n = dossier / f"{piege.id}.yaml", 1
        while chemin.exists():
            n += 1
            chemin = dossier / f"{piege.id}_{n}.yaml"
        chemin.write_text(_yaml(piege), encoding="utf-8")
        ecrits.append(chemin)
    return ecrits


def _dans_le_depot_public(chemin: Path) -> bool:
    return chemin.resolve().is_relative_to(DEPOT_PUBLIC)


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.proposition_pieges",
        description="Propose des Lettres piégées à relire, à partir des lettres validées.",
    )
    analyseur.add_argument(
        "--depot", type=Path, required=True, help="le clone local du Dépôt emploi"
    )
    analyseur.add_argument(
        "--lettre",
        action="append",
        help="une lettre validée (chemin relatif, répétable) ; défaut : celles sans Lettre piégée",
    )
    analyseur.add_argument(
        "--max-lettres", type=int, help="au plus ce nombre de lettres (un appel LLM par lettre)"
    )
    analyseur.add_argument(
        "--variantes", type=int, choices=(2, 3), default=3, help="variantes par lettre (défaut 3)"
    )
    return analyseur.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    reglages: Settings | None = None,
    fabrique_socle: FabriqueSocle | None = None,
) -> int:
    arguments = _arguments(argv)
    racine: Path = arguments.depot.expanduser()
    if _dans_le_depot_public(racine):
        print(
            f"Refusé : {racine} est dans le dépôt public de l'assistant ; les Lettres piégées"
            " réelles restent dans le Dépôt emploi.",
            file=sys.stderr,
        )
        return 1
    if not (racine / "CLAUDE.md").is_file() or not (racine / "lettre_motivation").is_dir():
        print(f"Refusé : {racine} n'est pas un clone du Dépôt emploi.", file=sys.stderr)
        return 1
    jeu = ServiceDepot(racine).jeu_redaction()
    if arguments.lettre:
        inconnues = set(arguments.lettre) - {lettre.chemin for lettre in jeu.lettres_saines}
        if inconnues:
            print(f"Refusé : lettres validées inconnues : {sorted(inconnues)}", file=sys.stderr)
            return 1
        lettres = [lettre for lettre in jeu.lettres_saines if lettre.chemin in arguments.lettre]
    else:
        piegees = {piege.source for piege in jeu.pieges}
        lettres = [lettre for lettre in jeu.lettres_saines if lettre.chemin not in piegees]
    lettres = lettres[: arguments.max_lettres] if arguments.max_lettres else lettres
    if not lettres:
        print("Aucune lettre validée à piéger.")
        return 0
    print(f"{len(lettres)} lettres, un appel LLM chacune : {[x.chemin for x in lettres]}")

    reglages = reglages or Settings()
    with tempfile.TemporaryDirectory() as dossier:
        engine = create_engine(f"sqlite:///{Path(dossier) / 'propositions.db'}")
        Base.metadata.create_all(engine)
        try:
            socle = (
                fabrique_socle(engine, reglages)
                if fabrique_socle
                else SocleLLM.depuis_reglages(
                    reglages, engine, pseudonymes=pseudonymes_des_reglages(reglages)
                )
            )
            pieges, refus = asyncio.run(proposer(jeu, lettres, socle, arguments.variantes))
        finally:
            engine.dispose()
    ecrits = ecrire(racine / A_RELIRE, pieges)
    print(f"{len(ecrits)} propositions écrites dans {racine / A_RELIRE}, à relire :")
    for chemin in ecrits:
        print(f"  {chemin.name}")
    if refus:
        print(f"{len(refus)} propositions refusées par le code :")
        for r in refus:
            print(f"  {r.lettre} ({r.categorie}) : {r.raison}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
