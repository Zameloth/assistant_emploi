"""L'expérience Langfuse d'une passe de la campagne (#69), par l'API publique de Langfuse.

Les traces partent par OpenTelemetry (`llm.traces`) ; ici on ajoute ce que l'OTel ne porte pas :
un dataset du golden set (une entrée par Offre, avec son Label attendu), et pour chaque passe un
run dont chaque ligne relie l'entrée du dataset à la trace de l'Offre. Langfuse compare alors
les runs entre eux (version du prompt, modèle, effort : voir les marqueurs de la passe).

Le texte des Offres n'est pas envoyé dans le dataset : il reste dans le Dépôt emploi (il est dans
les traces, comme celui de toute Adéquation).
"""

from base64 import b64encode
from collections.abc import Sequence

import httpx

from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import OffreLabellisee
from assistant_emploi.evaluation.campagne import Passe

DATASET_PAR_DEFAUT = "golden-set"


class ExperienceLangfuse:
    def __init__(self, client: httpx.Client, *, dataset: str = DATASET_PAR_DEFAUT):
        self.client = client
        self._dataset = dataset

    @classmethod
    def depuis_reglages(cls, reglages: Settings) -> "ExperienceLangfuse | None":
        """L'expérience de l'instance Langfuse des réglages, ou `None` sans Langfuse configuré."""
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
        )
        return cls(client)

    def _poster(self, chemin: str, corps: dict) -> None:
        self.client.post(f"/api/public/{chemin}", json=corps).raise_for_status()

    def enregistrer(self, passe: Passe, offres: Sequence[OffreLabellisee]) -> None:
        """Crée (ou met à jour : les identifiants sont stables) le dataset et ses entrées, puis le
        run de la passe, avec un lien vers la trace de chaque Offre qui en a une."""
        self._poster(
            "datasets",
            {"name": self._dataset, "description": "Golden set du matching (campagne #69)"},
        )
        for offre in offres:
            self._poster(
                "dataset-items",
                {
                    "datasetName": self._dataset,
                    "id": self._item(offre.id),
                    "input": {
                        "id_golden": offre.id,
                        "intitule": offre.intitule,
                        "entreprise": offre.entreprise,
                    },
                    "expectedOutput": {"label": offre.label.valeur},
                    "metadata": {"pieges": list(offre.pieges)},
                },
            )
        m = passe.marqueurs
        resultats = {r.id: r for r in passe.resultats}
        for offre in offres:
            trace_id = passe.traces.get(offre.id)
            if trace_id is None or passe.nom_du_run is None:
                continue
            resultat = resultats[offre.id]
            self._poster(
                "dataset-run-items",
                {
                    "runName": passe.nom_du_run,
                    "datasetItemId": self._item(offre.id),
                    "traceId": trace_id,
                    "metadata": {
                        "version_prompt_pre_tri": m.version_prompt_pre_tri,
                        "version_prompt_adequation_complete": m.version_prompt_complete,
                        "modele_triage": m.modele_triage,
                        "modele_adequation": m.modele_complete,
                        "effort": m.effort,
                        "verdict": resultat.verdict,
                        "score": resultat.score,
                        "elimination": resultat.elimination,
                    },
                },
            )

    def _item(self, id_golden: str) -> str:
        return f"{self._dataset}:{id_golden}"
