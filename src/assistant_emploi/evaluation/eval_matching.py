"""Commande de la campagne d'évaluation du matching (#9, #69) : `make eval`.

    python -m assistant_emploi.evaluation.eval_matching
    python -m assistant_emploi.evaluation.eval_matching --bake-off \\
        --modeles anthropic/claude-haiku-5.5 --efforts low,medium,high

Lit le golden set du Dépôt emploi (`DEPOT_API_URL`) et passe ses Offres dans le pipeline
d'Adéquation, dans une base jetable : ni la base du Projet ni le Dépôt ne sont écrits. Imprime les
métriques et le seuil de l'Alerte immédiate, à reporter à la main dans `attentes.yaml` (la
commande n'écrit pas ce fichier). Avec Langfuse configuré, chaque passe devient un run
d'un dataset du golden set, relié aux traces des Offres. Sort en erreur (code 1) si le golden set
est vide ou si Langfuse refuse l'export (le rapport est déjà imprimé).

Coûte de vrais appels LLM en `LLM_MODE=reel` : à lancer à la main, à chaque changement de prompt
ou de modèle, là où le service Dépôt est joignable (le conteneur `worker` sur aspire).
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from typing import Protocol, get_args

import httpx

from assistant_emploi.config import Effort, Settings
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.fichiers import GoldenSet, OffreLabellisee
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.campagne import (
    Configuration,
    FabriqueSocle,
    Passe,
    bake_off,
    passer_golden_set,
)
from assistant_emploi.evaluation.experience_langfuse import ExperienceLangfuse
from assistant_emploi.evaluation.metriques import calculer_metriques
from assistant_emploi.evaluation.rapport import rapport_configuration, rapport_passe
from assistant_emploi.horloge import HorlogeReelle
from assistant_emploi.llm import traces_du_processus

REPETITIONS_DU_BAKE_OFF = 3


class Experience(Protocol):
    def enregistrer(self, passe: Passe, offres: Sequence[OffreLabellisee]) -> None: ...


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.eval_matching",
        description="Passe le golden set dans le pipeline d'Adéquation et mesure le matching.",
    )
    analyseur.add_argument(
        "--bake-off",
        action="store_true",
        help="croise les modèles de triage et les efforts, chaque configuration répétée",
    )
    analyseur.add_argument(
        "--modeles",
        help="bake-off : modèles de triage, séparés par des virgules (défaut : LLM_MODELE_TRIAGE)",
    )
    analyseur.add_argument(
        "--efforts",
        default="low,medium,high",
        help="bake-off : efforts de raisonnement, séparés par des virgules",
    )
    analyseur.add_argument(
        "--repetitions",
        type=int,
        default=REPETITIONS_DU_BAKE_OFF,
        help=f"bake-off : répétitions par configuration (défaut : {REPETITIONS_DU_BAKE_OFF})",
    )
    analyseur.add_argument("--nom", help="préfixe du nom des runs Langfuse (défaut : la date)")
    analyseur.add_argument(
        "--sans-langfuse", action="store_true", help="n'exporte pas d'expérience Langfuse"
    )
    arguments = analyseur.parse_args(argv)
    efforts = [e.strip() for e in arguments.efforts.split(",") if e.strip()]
    for effort in efforts:
        if effort not in get_args(Effort):
            analyseur.error(f"effort {effort!r} refusé : low, medium ou high")
    arguments.efforts = efforts
    return arguments


def main(
    argv: Sequence[str] | None = None,
    *,
    reglages: Settings | None = None,
    depot: Depot | None = None,
    fabrique_socle: FabriqueSocle | None = None,
    experience: Experience | None = None,
) -> int:
    arguments = _arguments(argv)
    reglages = reglages or Settings()
    golden: GoldenSet = (depot or client_depot(reglages)).golden_set()
    if not golden.offres:
        print(
            f"Refusé : golden set vide ({len(golden.illisibles)} fichiers illisibles).",
            file=sys.stderr,
        )
        return 1
    if golden.illisibles:
        print(f"{len(golden.illisibles)} fichiers illisibles ignorés : {golden.illisibles}")
    if experience is None and not arguments.sans_langfuse:
        experience = ExperienceLangfuse.depuis_reglages(reglages)
    prefixe = arguments.nom or HorlogeReelle().maintenant().strftime("eval-%Y%m%d-%H%M")

    with traces_du_processus(reglages) as traces:
        if arguments.bake_off:
            configurations = [
                Configuration(modele.strip(), effort)
                for modele in (arguments.modeles or reglages.llm_modele_triage).split(",")
                for effort in arguments.efforts
            ]
            resultats = asyncio.run(
                bake_off(
                    golden.offres,
                    configurations,
                    reglages=reglages,
                    repetitions=arguments.repetitions,
                    fabrique_socle=fabrique_socle,
                    prefixe_du_run=prefixe,
                )
            )
            passes = [p for r in resultats for p in r.passes]
        else:
            nom = (
                f"{prefixe}-{reglages.llm_modele_triage}-{reglages.llm_effort_triage}"
                f"-{reglages.llm_effort_redaction}"
            )
            passes = [
                asyncio.run(
                    passer_golden_set(
                        golden.offres,
                        reglages=reglages,
                        fabrique_socle=fabrique_socle,
                        nom_du_run=nom,
                    )
                )
            ]
        if traces is not None:
            traces.force_flush()  # avant de relier les runs aux traces

    if arguments.bake_off:
        print("\n\n".join(rapport_configuration(r) for r in resultats))
    else:
        print(rapport_passe(calculer_metriques(passes[0].resultats), passes[0].marqueurs))
    return _exporter(passes, golden.offres, experience, sans=arguments.sans_langfuse)


def _exporter(
    passes: list[Passe],
    offres: Sequence[OffreLabellisee],
    experience: Experience | None,
    *,
    sans: bool,
) -> int:
    print()
    if sans:
        print("Langfuse ignoré (--sans-langfuse).")
        return 0
    if experience is None:
        print("Langfuse non configuré : aucune expérience exportée.")
        return 0
    try:
        for passe in passes:
            experience.enregistrer(passe, offres)
    except httpx.HTTPError as erreur:
        print(f"Export Langfuse échoué : {erreur}", file=sys.stderr)
        return 1
    print(f"{len(passes)} runs exportés vers Langfuse.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
