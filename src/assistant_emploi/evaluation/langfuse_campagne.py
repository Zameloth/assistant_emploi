"""Ce que la campagne dit à Langfuse (#69), version 4.91 auto-hébergée.

Deux canaux, dans l'ordre :

1. Avant la passe, l'API publique crée le dataset du golden set et ses entrées (`DatasetLangfuse`) :
   `POST /api/public/v2/datasets` (upsert par nom, rend l'`id` du dataset) puis
   `POST /api/public/dataset-items` (upsert par `id`).
2. Pendant la passe, la trace de chaque Offre porte des attributs OTel d'expérience
   (`attributs_experience`). C'est le seul lien trace <-> expérience : en mode d'écriture
   `events_only` (le défaut de Langfuse 4.91), `POST /api/public/dataset-run-items` n'écrit plus
   rien, il rend un identifiant stable. Les noms d'attributs sont ceux de l'ingestion OTel de
   Langfuse (`packages/shared/src/server/otel/attributes.ts`) et du SDK Python v4.
3. Après chaque passe, `POST /api/public/scores` (en lot) note chaque Offre sur son span racine
   (`scores_langfuse`) et le run par ses métriques, rattachées par `datasetRunId` à l'identifiant
   de l'expérience. La comparaison des items lit les scores de la trace et de son span racine
   (`experimentItemScoreCTE`, `repositories/experiments.ts`), la liste des runs ceux dont le
   `dataset_run_id` est l'expérience. Langfuse rejette en silence, à l'ingestion, un score qu'il
   juge invalide : les types et valeurs sont donc fixés ici (BOOLEAN 0 ou 1).

Le texte des Offres n'est pas envoyé dans le dataset : il reste dans le Dépôt emploi (il est dans
les traces, comme celui de toute Adéquation).
"""

import hashlib
import json
from base64 import b64encode
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
from opentelemetry.util.types import AttributeValue

from assistant_emploi.adequation.pipeline import AdequationLue
from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import OffreLabellisee
from assistant_emploi.evaluation.marqueurs import Marqueurs
from assistant_emploi.evaluation.metriques import (
    METRIQUES,
    SEUIL_ALERTE,
    ResultatOffre,
    calculer_metriques,
)

DATASET_PAR_DEFAUT = "golden-set"
ENVIRONNEMENT_D_EXPERIENCE = "sdk-experiment"
"""L'environnement que le SDK Langfuse donne aux traces d'une expérience."""


@dataclass(frozen=True)
class DatasetCree:
    """Le dataset créé dans Langfuse : son nom (qui préfixe les identifiants d'entrée) et son id."""

    nom: str
    id: str


def id_item(id_golden: str, dataset: str = DATASET_PAR_DEFAUT) -> str:
    """L'identifiant, stable, de l'entrée du dataset d'une Offre du golden set."""
    return f"{dataset}:{id_golden}"


def id_experience(nom_du_run: str, dataset: DatasetCree | None) -> str:
    """L'identifiant de l'expérience d'un run : stable pour un même dataset et un même nom (un
    nom réutilisé fusionne deux campagnes)."""
    dataset_id = dataset.id if dataset else ""
    return hashlib.sha256(f"{dataset_id}:{nom_du_run}".encode()).hexdigest()[:16]


def attributs_de_trace(
    offre: OffreLabellisee, marqueurs: Marqueurs, nom_du_run: str | None
) -> dict[str, AttributeValue]:
    """Les attributs de trace que Langfuse filtre : session (le run), tags, version du prompt de
    l'Adéquation et métadonnées (Label et configuration)."""
    attributs: dict[str, AttributeValue] = {
        "langfuse.trace.tags": marqueurs.tags(),
        "langfuse.version": marqueurs.version_prompt_adequation,
        "langfuse.trace.metadata.id_golden": offre.id,
        "langfuse.trace.metadata.label": offre.label.valeur,
    }
    for cle, valeur in marqueurs.metadonnees().items():
        attributs[f"langfuse.trace.metadata.{cle}"] = valeur
    if nom_du_run:
        attributs["session.id"] = nom_du_run
    return attributs


def attributs_racine(
    offre: OffreLabellisee, adequation: AdequationLue
) -> dict[str, AttributeValue]:
    """L'entrée et la sortie du span racine : la comparaison des items d'une expérience les lit
    sur cette ligne. Jamais le texte de l'Offre, ni le Label (déjà en sortie attendue)."""
    return {
        "langfuse.observation.input": json.dumps(
            {"id_golden": offre.id, "intitule": offre.intitule, "entreprise": offre.entreprise},
            ensure_ascii=False,
        ),
        "langfuse.observation.output": json.dumps(
            {
                "verdict": adequation.verdict,
                "score": adequation.score,
                "elimination": adequation.etape_elimination,
                "alerte_immediate": adequation.alerte_immediate,
            }
        ),
    }


def attributs_racine_echec(offre: OffreLabellisee, erreur: Exception) -> dict[str, AttributeValue]:
    """L'entrée et la sortie du span racine quand le modèle n'a rendu aucune sortie valide."""
    return {
        "langfuse.observation.input": json.dumps(
            {"id_golden": offre.id, "intitule": offre.intitule, "entreprise": offre.entreprise},
            ensure_ascii=False,
        ),
        "langfuse.observation.output": json.dumps(
            {"echec_sortie": f"{type(erreur).__name__}: {erreur}"}, ensure_ascii=False
        ),
        "langfuse.observation.level": "WARNING",
    }


def attributs_experience(
    offre: OffreLabellisee,
    marqueurs: Marqueurs,
    *,
    nom_du_run: str,
    dataset: DatasetCree | None,
    root_observation_id: str,
) -> dict[str, AttributeValue]:
    """Les attributs d'expérience de la trace d'une Offre, à poser sur son span racine et sur
    tous ses descendants (`llm.traces.propager_attributs`). `root_observation_id` est l'identifiant
    du span racine : Langfuse ne compte une entrée d'expérience que sur la ligne où il égale
    `span_id`."""
    dataset_id = dataset.id if dataset else None
    attributs: dict[str, AttributeValue] = {
        "langfuse.experiment.id": id_experience(nom_du_run, dataset),
        "langfuse.experiment.name": nom_du_run,
        "langfuse.experiment.item.id": id_item(
            offre.id, dataset.nom if dataset else DATASET_PAR_DEFAUT
        ),
        "langfuse.experiment.item.expected_output": json.dumps({"label": offre.label.valeur}),
        "langfuse.experiment.item.root_observation_id": root_observation_id,
        "langfuse.environment": ENVIRONNEMENT_D_EXPERIENCE,
    }
    if dataset_id:
        attributs["langfuse.experiment.dataset.id"] = dataset_id
    for cle, valeur in marqueurs.metadonnees().items():
        attributs[f"langfuse.experiment.metadata.{cle}"] = valeur
    return attributs


_CLASSEMENTS = {
    ("go", True): "go_retenue",
    ("go", False): "go_ratee",
    ("no-go", True): "no-go_retenue",
    ("no-go", False): "no-go_ecartee",
}
"""Retenue : l'Offre arrive au Digest (Verdict « postuler » ou « à condition », non éliminée),
comme pour le rappel sur go (#9)."""


def _retenue(resultat: ResultatOffre) -> bool:
    return resultat.elimination is None and resultat.verdict in (
        "postuler",
        "postuler_sous_condition",
    )


def _score_offre(r: ResultatOffre, nom: str, type_: str, valeur: object) -> dict:
    return {
        "id": f"{r.trace_id}:{nom}",
        "name": nom,
        "traceId": r.trace_id,
        "observationId": r.span_racine_id,
        "environment": ENVIRONNEMENT_D_EXPERIENCE,
        "dataType": type_,
        "value": valeur,
    }


def scores_langfuse(resultats: Sequence[ResultatOffre], experience_id: str | None) -> list[dict]:
    """Les scores Langfuse d'une passe, aux identifiants stables (renvoyés, ils remplacent).

    Par Offre, sur son span racine : `echec_sortie` ; si le modèle a rendu une sortie, `juste`
    (l'arrivée au Digest comparée au Label) et `classement` (filtrable) ; avec une Adéquation
    complète, `score_adequation`, `drapeau_incoherence` et `citations_introuvables`. Une Offre sans
    texte complet (hors des métriques) ou sans trace n'est pas notée.

    Par run, avec `experience_id` : chaque métrique chiffrée de la passe et le seuil d'Alerte
    immédiate calculé (les pourcentages en fraction, de 0 à 1) ; une métrique indéfinie n'a pas
    de score plutôt qu'un zéro."""
    scores: list[dict] = []
    for r in resultats:
        if r.sans_texte_complet or not (r.trace_id and r.span_racine_id):
            continue
        scores.append(_score_offre(r, "echec_sortie", "BOOLEAN", int(r.echec_sortie)))
        if r.echec_sortie:
            continue
        retenue = _retenue(r)
        scores += [
            _score_offre(r, "juste", "BOOLEAN", int(retenue == (r.label == "go"))),
            _score_offre(r, "classement", "CATEGORICAL", _CLASSEMENTS[(r.label, retenue)]),
        ]
        if r.verdict is not None:
            if r.score is not None:
                scores.append(_score_offre(r, "score_adequation", "NUMERIC", float(r.score)))
            scores += [
                _score_offre(r, "drapeau_incoherence", "BOOLEAN", int(r.drapeau_incoherence)),
                _score_offre(r, "citations_introuvables", "NUMERIC", r.citations_introuvables),
            ]
    if experience_id:
        metriques = calculer_metriques(resultats)
        for definition in (*METRIQUES, SEUIL_ALERTE):
            valeur = definition.valeur(metriques)
            if valeur is None:
                continue
            scores.append(
                {
                    "id": f"{experience_id}:{definition.nom}",
                    "name": definition.nom,
                    "datasetRunId": experience_id,
                    "environment": ENVIRONNEMENT_D_EXPERIENCE,
                    "dataType": "NUMERIC",
                    "value": float(valeur),
                }
            )
    return scores


class ScoresRefuses(Exception):
    """Langfuse a refusé une partie d'un lot de scores (réponse 207)."""


class DatasetLangfuse:
    def __init__(self, client: httpx.Client, *, dataset: str = DATASET_PAR_DEFAUT):
        self._client = client
        self._dataset = dataset

    @classmethod
    def depuis_reglages(
        cls, reglages: Settings, transport: httpx.BaseTransport | None = None
    ) -> "DatasetLangfuse | None":
        """Le dataset de l'instance Langfuse des réglages, ou `None` sans Langfuse configuré."""
        if not (
            reglages.langfuse_host and reglages.langfuse_public_key and reglages.langfuse_secret_key
        ):
            return None
        identifiants = (
            f"{reglages.langfuse_public_key}:{reglages.langfuse_secret_key.get_secret_value()}"
        )
        jeton = b64encode(identifiants.encode()).decode()
        client = httpx.Client(
            base_url=reglages.langfuse_host.rstrip("/"),
            headers={"Authorization": f"Basic {jeton}"},
            timeout=30,
            transport=transport,
        )
        return cls(client)

    def _poster(self, chemin: str, corps: dict) -> dict:
        reponse = self._client.post(f"/api/public/{chemin}", json=corps)
        reponse.raise_for_status()
        return reponse.json()

    def preparer(self, offres: Sequence[OffreLabellisee]) -> DatasetCree:
        """Crée (ou met à jour : upserts) le dataset et une entrée par Offre, avec son Label
        attendu ; rend le dataset, dont les traces de l'expérience portent le nom et l'id."""
        dataset = self._poster(
            "v2/datasets",
            {"name": self._dataset, "description": "Golden set du matching (campagne #69)"},
        )
        for offre in offres:
            self._poster(
                "dataset-items",
                {
                    "datasetName": self._dataset,
                    "id": id_item(offre.id, self._dataset),
                    "input": {
                        "id_golden": offre.id,
                        "intitule": offre.intitule,
                        "entreprise": offre.entreprise,
                    },
                    "expectedOutput": {"label": offre.label.valeur},
                    "metadata": {"pieges": list(offre.pieges)},
                },
            )
        return DatasetCree(nom=self._dataset, id=dataset["id"])

    def noter(self, scores: Sequence[dict]) -> None:
        """Envoie un lot de scores (`scores_langfuse`) ; lève `ScoresRefuses` si Langfuse en
        refuse une partie, une erreur HTTP s'il refuse le lot."""
        if not scores:
            return
        reponse = self._client.post("/api/public/scores", json=list(scores))
        reponse.raise_for_status()
        if reponse.status_code == 207:
            corps = reponse.json()
            messages = "; ".join(e.get("message", "?") for e in corps.get("errors", []))
            raise ScoresRefuses(f"{corps.get('rejected', '?')} scores refusés : {messages}")
