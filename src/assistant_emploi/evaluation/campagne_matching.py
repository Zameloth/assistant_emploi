"""Commande de la campagne d'évaluation du matching (#9, #69) : `make eval`.

    python -m assistant_emploi.evaluation.campagne_matching
    python -m assistant_emploi.evaluation.campagne_matching --bake-off \\
        --modeles-pre-tri anthropic/claude-haiku-5.5 \\
        --modeles-adequation openai/gpt-6-luna,deepseek/deepseek-v4.1-flash-1017@deepinfra \\
        --efforts-pre-tri low,medium,high --efforts-adequation high

Bake-off du Pré-tri ci-dessus : l'Adéquation complète reste à `high` (l'effort recommandé par le
bake-off de l'Adéquation) pendant que l'effort du Pré-tri varie. `--efforts` seul vaut pour les
deux passes ; une option propre à une passe l'emporte pour cette passe.

Lit le golden set du Dépôt emploi (`DEPOT_API_URL`) et passe ses Offres dans le pipeline
d'Adéquation, dans une base jetable : ni la base du Projet ni le Dépôt ne sont écrits. Imprime les
métriques et le seuil de l'Alerte immédiate, à reporter à la main dans `attentes.yaml` (la
commande n'écrit pas ce fichier). Avec Langfuse configuré, le dataset du golden set est créé avant
la passe, la trace de chaque Offre porte les attributs d'une expérience (un run par passe), et
chaque passe finie y est notée (scores par Offre et métriques du run).
Sort en erreur (code 1) si le golden set est vide ou si Langfuse refuse le dataset (avant tout
appel LLM).

Coûte de vrais appels LLM en `LLM_MODE=reel` : à lancer à la main, à chaque changement de prompt
ou de modèle, là où le service Dépôt est joignable (le conteneur `worker` sur aspire).
"""

import argparse
import asyncio
import secrets
import sys
from collections.abc import Sequence
from itertools import product
from typing import Protocol, get_args

import httpx

from assistant_emploi.config import Effort, Settings
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.fichiers import OffreLabellisee
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.campagne import (
    Configuration,
    FabriqueSocle,
    Passe,
    bake_off,
    passer_golden_set,
    separer_hebergeur,
)
from assistant_emploi.evaluation.langfuse_campagne import (
    DatasetCree,
    DatasetLangfuse,
    ScoresRefuses,
    scores_langfuse,
)
from assistant_emploi.evaluation.marqueurs import Marqueurs
from assistant_emploi.evaluation.rapport import rapport_configuration, rapport_passe
from assistant_emploi.horloge import HorlogeReelle
from assistant_emploi.llm import traces_du_processus

REPETITIONS_DU_BAKE_OFF = 3


class Dataset(Protocol):
    def preparer(self, offres: Sequence[OffreLabellisee]) -> DatasetCree: ...

    def noter(self, scores: Sequence[dict]) -> None: ...


class NoteurDesPasses:
    """Envoie les scores de chaque passe finie à Langfuse. Un refus n'arrête pas la campagne :
    la passe est payée, son rapport s'imprime ; il est signalé, et compté."""

    def __init__(self, dataset: Dataset):
        self._dataset = dataset
        self.refus = 0

    def __call__(self, passe: Passe) -> None:
        try:
            self._dataset.noter(scores_langfuse(passe.resultats, passe.experience_id))
        except (httpx.HTTPError, ScoresRefuses) as erreur:
            self.refus += 1
            print(
                f"Scores Langfuse non envoyés pour le run {passe.nom_du_run} : {erreur}",
                file=sys.stderr,
            )


def prefixe_par_defaut() -> str:
    """Le préfixe des runs d'une campagne : la date à la seconde et un suffixe aléatoire. Deux
    campagnes de même nom fusionnent dans une seule expérience Langfuse (son identifiant vient du
    dataset et du nom du run) : un `--nom` explicite doit donc être unique à son auteur."""
    return HorlogeReelle().maintenant().strftime("campagne-%Y%m%d-%H%M%S-") + secrets.token_hex(2)


def _liste(texte: str | None, defaut: str) -> list[str]:
    return [element.strip() for element in (texte or defaut).split(",") if element.strip()]


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.campagne_matching",
        description="Passe le golden set dans le pipeline d'Adéquation et mesure le matching.",
    )
    analyseur.add_argument(
        "--bake-off",
        action="store_true",
        help="croise les modèles et les efforts, chaque configuration répétée",
    )
    analyseur.add_argument(
        "--modeles-pre-tri",
        help="bake-off : modèles du Pré-tri, séparés par des virgules (défaut :"
        " LLM_MODELE_TRIAGE) ; modele@hebergeur impose un hébergeur OpenRouter, sans repli",
    )
    analyseur.add_argument(
        "--modeles-adequation",
        help="bake-off : modèles de l'Adéquation complète (défaut : LLM_MODELE_REDACTION) ;"
        " modele@hebergeur comme pour le Pré-tri",
    )
    analyseur.add_argument(
        "--efforts",
        default="low,medium,high",
        help="bake-off : efforts de raisonnement, séparés par des virgules, pour les deux passes"
        " (Pré-tri et Adéquation complète) qui n'ont pas leur option propre",
    )
    analyseur.add_argument(
        "--efforts-pre-tri",
        help="bake-off : efforts du Pré-tri seul, séparés par des virgules (défaut : --efforts)",
    )
    analyseur.add_argument(
        "--efforts-adequation",
        help="bake-off : efforts de l'Adéquation complète seule, séparés par des virgules"
        " (défaut : --efforts)",
    )
    analyseur.add_argument(
        "--repetitions",
        type=int,
        default=REPETITIONS_DU_BAKE_OFF,
        help=f"bake-off : répétitions par configuration (défaut : {REPETITIONS_DU_BAKE_OFF})",
    )
    analyseur.add_argument(
        "--nom",
        help="préfixe du nom des runs Langfuse ; réutilisé, il fusionne les expériences"
        " (défaut : date à la seconde et suffixe aléatoire)",
    )
    analyseur.add_argument(
        "--sans-langfuse", action="store_true", help="n'exporte ni dataset ni expérience Langfuse"
    )
    arguments = analyseur.parse_args(argv)
    arguments.efforts = _liste(arguments.efforts, "")
    arguments.efforts_pre_tri_donnes = arguments.efforts_pre_tri is not None
    arguments.efforts_adequation_donnes = arguments.efforts_adequation is not None
    arguments.efforts_pre_tri = _liste(arguments.efforts_pre_tri, ",".join(arguments.efforts))
    arguments.efforts_adequation = _liste(arguments.efforts_adequation, ",".join(arguments.efforts))
    for modele in _liste(arguments.modeles_pre_tri, "") + _liste(arguments.modeles_adequation, ""):
        try:
            separer_hebergeur(modele)
        except ValueError as erreur:
            analyseur.error(f"{erreur} (écrire modele@hebergeur)")
    for effort in (*arguments.efforts, *arguments.efforts_pre_tri, *arguments.efforts_adequation):
        if effort not in get_args(Effort):
            analyseur.error(f"effort {effort!r} refusé : low, medium ou high")
    return arguments


def _couples_d_efforts(arguments: argparse.Namespace) -> list[tuple[str, str]]:
    """Les couples (effort du Pré-tri, effort de l'Adéquation) du bake-off. Avec `--efforts` seul,
    un effort commun aux deux passes (comme avant : trois efforts font trois couples) ; dès qu'une
    option propre à une passe est donnée, le produit des deux listes."""
    if arguments.efforts_pre_tri_donnes or arguments.efforts_adequation_donnes:
        return list(product(arguments.efforts_pre_tri, arguments.efforts_adequation))
    return [(effort, effort) for effort in arguments.efforts]


def _lancer(
    arguments: argparse.Namespace,
    offres: Sequence[OffreLabellisee],
    reglages: Settings,
    fabrique_socle: FabriqueSocle | None,
    prefixe: str,
    dataset_cree: DatasetCree | None,
    noter: NoteurDesPasses | None,
) -> tuple[list[Passe], str]:
    """Les passes de la campagne, et leur rapport."""
    if not arguments.bake_off:
        passe = asyncio.run(
            passer_golden_set(
                offres,
                reglages=reglages,
                fabrique_socle=fabrique_socle,
                nom_du_run=Marqueurs.depuis_reglages(reglages).nom_du_run(prefixe),
                dataset=dataset_cree,
                noter=noter,
            )
        )
        return [passe], rapport_passe(passe)
    configurations = [
        Configuration(pre_tri, adequation, effort_pre_tri, effort_adequation)
        for pre_tri in _liste(arguments.modeles_pre_tri, reglages.llm_modele_triage)
        for adequation in _liste(arguments.modeles_adequation, reglages.llm_modele_redaction)
        for effort_pre_tri, effort_adequation in _couples_d_efforts(arguments)
    ]
    resultats = asyncio.run(
        bake_off(
            offres,
            configurations,
            reglages=reglages,
            repetitions=arguments.repetitions,
            fabrique_socle=fabrique_socle,
            prefixe_du_run=prefixe,
            dataset=dataset_cree,
            noter=noter,
        )
    )
    passes = [passe for resultat in resultats for passe in resultat.passes]
    return passes, "\n\n".join(rapport_configuration(r) for r in resultats)


def main(
    argv: Sequence[str] | None = None,
    *,
    reglages: Settings | None = None,
    depot: Depot | None = None,
    fabrique_socle: FabriqueSocle | None = None,
    dataset: Dataset | None = None,
) -> int:
    arguments = _arguments(argv)
    reglages = reglages or Settings()
    golden = (depot or client_depot(reglages)).golden_set()
    if not golden.offres:
        print(
            f"Refusé : golden set vide ({len(golden.illisibles)} fichiers illisibles).",
            file=sys.stderr,
        )
        return 1
    if golden.illisibles:
        print(f"{len(golden.illisibles)} fichiers illisibles ignorés : {golden.illisibles}")
    if dataset is None and not arguments.sans_langfuse:
        dataset = DatasetLangfuse.depuis_reglages(reglages)
    dataset_cree = None
    if dataset is not None and not arguments.sans_langfuse:
        try:  # avant la passe : un Langfuse en panne ne doit pas coûter de vrais appels LLM
            dataset_cree = dataset.preparer(golden.offres)
        except httpx.HTTPError as erreur:
            print(f"Dataset Langfuse refusé, campagne non lancée : {erreur}", file=sys.stderr)
            return 1
    prefixe = arguments.nom or prefixe_par_defaut()

    noteur = None
    with traces_du_processus(reglages) as traces:
        if dataset is not None and dataset_cree is not None and traces is not None:
            noteur = NoteurDesPasses(dataset)
        passes, rapport = _lancer(
            arguments, golden.offres, reglages, fabrique_socle, prefixe, dataset_cree, noteur
        )
    print(rapport)
    print()
    if arguments.sans_langfuse:
        print("Langfuse ignoré (--sans-langfuse).")
    elif dataset_cree is None:
        print("Langfuse non configuré : aucune expérience exportée.")
    elif traces is None:
        print("Dataset Langfuse à jour, mais les traces ne sont pas exportées (réglages).")
    else:
        notes = f"{noteur.refus} runs sans scores" if noteur and noteur.refus else "notés"
        print(
            f"{len(passes)} runs d'expérience exportés vers Langfuse (dataset {dataset_cree.nom}),"
            f" {notes}."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
