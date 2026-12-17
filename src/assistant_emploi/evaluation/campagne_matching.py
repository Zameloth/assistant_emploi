"""Commande de la campagne d'évaluation du matching (#9, #69) : `make eval`.

    python -m assistant_emploi.evaluation.campagne_matching
    python -m assistant_emploi.evaluation.campagne_matching --bake-off \\
        --modeles-adequation openai/gpt-6-luna,deepseek/deepseek-v4.1-flash-1017@deepinfra \\
        --efforts low,medium,high
    python -m assistant_emploi.evaluation.campagne_matching --bake-off \\
        --modeles-pre-tri anthropic/claude-haiku-5.5,openai/gpt-6-luna \\
        --modeles-adequation anthropic/claude-haiku-5.5 \\
        --efforts-pre-tri low,medium --efforts-adequation high

Le second bake-off est celui du Pré-tri : ses modèles et son effort varient, l'Adéquation complète
reste fixe. `--efforts` seul vaut pour le Pré-tri et l'Adéquation complète, un couple par valeur ;
une option propre à l'une des deux se croise avec la liste de l'autre (`--efforts` explicite, ou
son option propre). La commande annonce ses configurations avant de les lancer.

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
from typing import Protocol, cast, get_args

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
    scores_langfuse,
)
from assistant_emploi.evaluation.marqueurs import Marqueurs
from assistant_emploi.evaluation.rapport import rapport_configuration, rapport_passe
from assistant_emploi.horloge import HorlogeReelle
from assistant_emploi.llm import traces_du_processus
from assistant_emploi.llm.notation_langfuse import ScoresRefuses

REPETITIONS_DU_BAKE_OFF = 3
EFFORTS_PAR_DEFAUT = "low,medium,high"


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
        help="bake-off : efforts de raisonnement, séparés par des virgules, communs au Pré-tri et à"
        f" l'Adéquation complète (un couple par valeur ; défaut : {EFFORTS_PAR_DEFAUT})."
        " Avec une option propre à une étape, il tient lieu de liste à l'autre étape",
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
    for modele in _liste(arguments.modeles_pre_tri, "") + _liste(arguments.modeles_adequation, ""):
        try:
            separer_hebergeur(modele)
        except ValueError as erreur:
            analyseur.error(f"{erreur} (écrire modele@hebergeur)")
    options_du_bake_off = {
        "--modeles-pre-tri": arguments.modeles_pre_tri,
        "--modeles-adequation": arguments.modeles_adequation,
        "--efforts": arguments.efforts,
        "--efforts-pre-tri": arguments.efforts_pre_tri,
        "--efforts-adequation": arguments.efforts_adequation,
    }
    if not arguments.bake_off:
        donnees = [nom for nom, valeur in options_du_bake_off.items() if valeur is not None]
        if donnees:
            analyseur.error(f"{', '.join(donnees)} : options du bake-off, ajouter --bake-off")
    else:
        arguments.couples_d_efforts = _couples_d_efforts(analyseur, arguments)
    return arguments


def _liste_d_efforts(
    analyseur: argparse.ArgumentParser, option: str, texte: str | None
) -> list[Effort] | None:
    """Les efforts d'une option : `None` si elle est absente ; une liste vide, un effort inconnu
    ou en double est refusé (un doublon paierait deux fois la même configuration)."""
    if texte is None:
        return None
    efforts = _liste(texte, "")
    if not efforts:
        analyseur.error(f"{option} : liste vide")
    for effort in efforts:
        if effort not in get_args(Effort):
            analyseur.error(f"{option} : effort {effort!r} refusé : low, medium ou high")
    if len(set(efforts)) != len(efforts):
        analyseur.error(f"{option} : efforts en double dans {texte!r}")
    return cast(list[Effort], efforts)


def _couples_d_efforts(
    analyseur: argparse.ArgumentParser, arguments: argparse.Namespace
) -> list[tuple[Effort, Effort]]:
    """Les couples (effort du Pré-tri, effort de l'Adéquation complète) du bake-off. `--efforts`
    seul : un effort commun aux deux étapes, un couple par valeur. Avec une option propre à une
    étape, le produit des deux listes ; l'autre liste est celle de `--efforts`, qu'il faut alors
    avoir écrit (sinon un oubli multiplierait les passes payantes par trois)."""
    communs = _liste_d_efforts(analyseur, "--efforts", arguments.efforts)
    pre_tri = _liste_d_efforts(analyseur, "--efforts-pre-tri", arguments.efforts_pre_tri)
    adequation = _liste_d_efforts(analyseur, "--efforts-adequation", arguments.efforts_adequation)
    if pre_tri is None and adequation is None:
        efforts = communs or cast(list[Effort], EFFORTS_PAR_DEFAUT.split(","))
        return [(effort, effort) for effort in efforts]
    if communs is None and (pre_tri is None or adequation is None):
        manquante = "--efforts-adequation" if adequation is None else "--efforts-pre-tri"
        analyseur.error(f"une seule option d'effort propre à une étape : donner aussi {manquante}")
    return list(product(pre_tri or communs or [], adequation or communs or []))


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
        for effort_pre_tri, effort_adequation in arguments.couples_d_efforts
    ]
    print(
        f"Bake-off : {len(configurations)} configurations x {arguments.repetitions} répétitions"
        f" = {len(configurations) * arguments.repetitions} passes"
    )
    for c in configurations:
        print(
            f"  Pré-tri {c.modele_pre_tri} (effort {c.effort_pre_tri}),"
            f" Adéquation complète {c.modele_adequation} (effort {c.effort_adequation})"
        )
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
