"""Commande de l'évaluation de la Passe de vérification (#14, #70) : `make eval-redaction`.

    python -m assistant_emploi.evaluation.campagne_redaction
    python -m assistant_emploi.evaluation.campagne_redaction --nom essai --sans-langfuse

Lit le jeu du Dépôt emploi (`DEPOT_API_URL`) : les Lettres piégées de
`evaluation/redaction/pieges/`, les lettres saines (les lettres validées de
`lettre_motivation/`), les Fiches projet et le `CLAUDE.md`. Passe chaque lettre dans la Passe
de vérification de production, une à une, et imprime le rappel sur les pièges par catégorie et
les faux signalements sur les lettres saines, face aux cibles de #14. Ni la base du Projet ni
le Dépôt ne sont écrits (les appels LLM sont journalisés dans une base jetable).

Avec Langfuse configuré, le dataset `lettres-piegees` est créé avant la passe (sans le texte des
lettres), la trace de chaque lettre porte les attributs d'une expérience, et la passe finie y est
notée (scores par lettre et métriques du run). Sort en erreur (code 1) si le jeu n'a aucune Lettre
piégée ou si Langfuse refuse le dataset (avant tout appel LLM).

Coûte de vrais appels LLM en `LLM_MODE=reel` : à lancer à la main, à chaque changement du prompt
ou du modèle de la Passe, là où le service Dépôt est joignable (le conteneur `worker`).
"""

import argparse
import asyncio
import json
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import httpx
from opentelemetry.trace import Span
from opentelemetry.util.types import AttributeValue
from pydantic_ai.exceptions import UnexpectedModelBehavior
from sqlalchemy import Engine, create_engine

from assistant_emploi import models  # noqa: F401  (toutes les tables : base jetable)
from assistant_emploi.config import Settings
from assistant_emploi.db import Base
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.fichiers import JeuRedaction, LettrePiegee, LettreValidee
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.campagne_matching import prefixe_par_defaut
from assistant_emploi.evaluation.langfuse_campagne import (
    ENVIRONNEMENT_D_EXPERIENCE,
    DatasetCree,
    attributs_d_item,
    id_experience,
)
from assistant_emploi.evaluation.metriques_redaction import (
    FAUX_SIGNALEMENTS_VISES,
    RAPPEL_VISE,
    RAPPEL_VISE_PAR_CATEGORIE,
    MetriquesRedaction,
    ResultatLettreSaine,
    ResultatPiege,
    calculer_metriques_redaction,
    piege_detecte,
)
from assistant_emploi.llm import Etage, JournalCouts, SocleLLM, traces_du_processus
from assistant_emploi.llm.notation_langfuse import ScoresRefuses, client_langfuse, poster_les_scores
from assistant_emploi.llm.traces import identifiant_de_trace, propager_attributs, span_de_tache
from assistant_emploi.redaction.donnees_personnelles import pseudonymes_des_reglages
from assistant_emploi.redaction.passe import PasseDeVerification
from assistant_emploi.redaction.rapport import RapportPasse

DATASET = "lettres-piegees"

FabriqueSocle = Callable[[Engine, Settings], SocleLLM]


def _socle_de_production(engine: Engine, reglages: Settings) -> SocleLLM:
    return SocleLLM.depuis_reglages(
        reglages, engine, pseudonymes=pseudonymes_des_reglages(reglages)
    )


def id_item_piege(piege: LettrePiegee) -> str:
    return f"{DATASET}:piege:{piege.id}"


def id_item_saine(lettre: LettreValidee) -> str:
    return f"{DATASET}:saine:{lettre.chemin}"


@dataclass(frozen=True)
class MarqueursRedaction:
    """Ce qui distingue une passe des autres dans Langfuse : le prompt, le modèle et l'effort de
    la Passe de vérification (étage `redaction`)."""

    version_prompt: str
    modele: str
    effort: str

    def metadonnees(self) -> dict[str, str]:
        return {
            "version_prompt_passe": self.version_prompt,
            "modele_passe": self.modele,
            "effort_passe": self.effort,
        }

    def tags(self) -> list[str]:
        return [
            "campagne-redaction",
            f"modele-passe:{self.modele}",
            f"effort-passe:{self.effort}",
            f"prompt:{self.version_prompt}",
        ]

    def nom_du_run(self, prefixe: str) -> str:
        return f"{prefixe}-passe-{self.modele}-{self.effort}"


@dataclass(frozen=True)
class PasseRedaction:
    pieges: list[ResultatPiege]
    saines: list[ResultatLettreSaine]
    marqueurs: MarqueursRedaction
    cout: Decimal | None
    nom_du_run: str | None = None
    experience_id: str | None = None

    @property
    def metriques(self) -> MetriquesRedaction:
        return calculer_metriques_redaction(self.pieges, self.saines)


@dataclass(frozen=True)
class _Mesure:
    rapport: RapportPasse | None
    trace_id: str | None
    span_racine_id: str | None


class _Evaluateur:
    def __init__(
        self,
        jeu: JeuRedaction,
        passe: PasseDeVerification,
        marqueurs: MarqueursRedaction,
        nom_du_run: str | None,
        dataset: DatasetCree | None,
    ):
        self._jeu = jeu
        self._passe = passe
        self._marqueurs = marqueurs
        self._nom_du_run = nom_du_run
        self._dataset = dataset

    async def piege(self, piege: LettrePiegee) -> ResultatPiege:
        attendu = {"statut": piege.statut, "emplacement": piege.emplacement}
        entree = {"piege": piege.id, "categorie": piege.categorie, "source": piege.source}
        mesure = await self._mesurer(piege.lettre, id_item_piege(piege), entree, attendu)
        if mesure.rapport is None:
            return ResultatPiege(
                id=piege.id,
                categorie=piege.categorie,
                detecte=False,
                conforme=False,
                autres_signalements=0,
                echec_sortie=True,
                trace_id=mesure.trace_id,
                span_racine_id=mesure.span_racine_id,
            )
        detection = piege_detecte(
            mesure.rapport,
            indices=piege.indices,
            statut=piege.statut,
            emplacement=piege.emplacement,
        )
        return ResultatPiege(
            id=piege.id,
            categorie=piege.categorie,
            detecte=detection.detecte,
            conforme=detection.conforme,
            autres_signalements=detection.autres_signalements,
            trace_id=mesure.trace_id,
            span_racine_id=mesure.span_racine_id,
        )

    async def saine(self, lettre: LettreValidee) -> ResultatLettreSaine:
        mesure = await self._mesurer(
            lettre.tex, id_item_saine(lettre), {"lettre_saine": lettre.chemin}, {"signalements": 0}
        )
        rapport = mesure.rapport
        return ResultatLettreSaine(
            chemin=lettre.chemin,
            faux_signalements=len(rapport.signalements) if rapport else 0,
            affirmations=len(rapport.affirmations) if rapport else 0,
            echec_sortie=rapport is None,
            trace_id=mesure.trace_id,
            span_racine_id=mesure.span_racine_id,
        )

    async def _mesurer(self, lettre_tex: str, item_id: str, entree: dict, attendu: dict) -> _Mesure:
        with span_de_tache("evaluation_redaction") as span:
            attributs = self._attributs(span, item_id, attendu)
            span.set_attribute("langfuse.observation.input", json.dumps(entree, ensure_ascii=False))
            try:
                with propager_attributs(span, attributs):
                    rapport = await self._passe.verifier(
                        lettre_tex=lettre_tex,
                        fiches=self._jeu.fiches_projet,
                        claude_md=self._jeu.claude_md,
                    )
            except UnexpectedModelBehavior as erreur:
                # Un défaut du modèle, que la campagne mesure ; une erreur d'API l'arrête.
                span.set_attributes(
                    {
                        "langfuse.observation.output": json.dumps(
                            {"echec_sortie": f"{type(erreur).__name__}: {erreur}"},
                            ensure_ascii=False,
                        ),
                        "langfuse.observation.level": "WARNING",
                    }
                )
                rapport = None
            else:
                span.set_attribute(
                    "langfuse.observation.output",
                    json.dumps(
                        {
                            "signalements": [
                                {
                                    "affirmation": a.affirmation,
                                    "statut": a.statut,
                                    "emplacement": f"{a.document}/{a.macro}",
                                }
                                for a in rapport.signalements
                            ]
                        },
                        ensure_ascii=False,
                    ),
                )
        trace_id = identifiant_de_trace(span)
        span_racine_id = format(span.get_span_context().span_id, "016x") if trace_id else None
        return _Mesure(rapport, trace_id, span_racine_id)

    def _attributs(self, span: Span, item_id: str, attendu: dict) -> dict[str, AttributeValue]:
        attributs: dict[str, AttributeValue] = {"langfuse.trace.tags": self._marqueurs.tags()}
        for cle, valeur in self._marqueurs.metadonnees().items():
            attributs[f"langfuse.trace.metadata.{cle}"] = valeur
        if self._nom_du_run:
            attributs["session.id"] = self._nom_du_run
            attributs |= attributs_d_item(
                item_id=item_id,
                expected_output=attendu,
                nom_du_run=self._nom_du_run,
                dataset=self._dataset,
                root_observation_id=format(span.get_span_context().span_id, "016x"),
                metadonnees=self._marqueurs.metadonnees(),
            )
        return attributs


async def passer_jeu(
    jeu: JeuRedaction,
    *,
    reglages: Settings,
    fabrique_socle: FabriqueSocle | None = None,
    prefixe: str | None = None,
    dataset: DatasetCree | None = None,
) -> PasseRedaction:
    """Passe chaque Lettre piégée, puis chaque lettre saine, dans la Passe de vérification de
    production, une à une. Le socle LLM suit `reglages` ; `fabrique_socle` le remplace (tests).
    Avec `prefixe`, la trace de chaque lettre porte les attributs de l'expérience Langfuse du run
    (liée à ce `dataset`)."""
    with tempfile.TemporaryDirectory() as dossier:
        engine = create_engine(f"sqlite:///{Path(dossier) / 'campagne.db'}")
        Base.metadata.create_all(engine)
        try:
            socle = (fabrique_socle or _socle_de_production)(engine, reglages)
            passe = PasseDeVerification(socle)
            marqueurs = MarqueursRedaction(
                version_prompt=passe.version_prompt,
                modele=socle.nom_du_modele(passe.prompt, etage=Etage.REDACTION),
                effort=reglages.llm_effort_redaction,
            )
            nom_du_run = marqueurs.nom_du_run(prefixe) if prefixe else None
            evaluateur = _Evaluateur(jeu, passe, marqueurs, nom_du_run, dataset)
            pieges = [await evaluateur.piege(p) for p in jeu.pieges]
            saines = [await evaluateur.saine(lettre) for lettre in jeu.lettres_saines]
            totaux = JournalCouts(engine).totaux_par_etage_et_jour()
        finally:
            engine.dispose()
    couts = [t.cout for t in totaux]
    return PasseRedaction(
        pieges,
        saines,
        marqueurs,
        cout=sum(couts, Decimal(0)) if any(t.appels > t.appels_sans_cout for t in totaux) else None,
        nom_du_run=nom_du_run,
        experience_id=id_experience(nom_du_run, dataset) if nom_du_run else None,
    )


# --- Rapport ------------------------------------------------------------------------------------


def _pourcentage(valeur: float | None) -> str:
    return "indéfini" if valeur is None else f"{valeur * 100:.1f} %".replace(".", ",")


def _decimal(valeur: float | None) -> str:
    return "indéfini" if valeur is None else f"{valeur:.2f}".replace(".", ",")


def rapport_redaction(passe: PasseRedaction) -> str:
    m, marqueurs = passe.metriques, passe.marqueurs
    lignes = [
        f"Passe de vérification : prompt {marqueurs.version_prompt}, modèle {marqueurs.modele},"
        f" effort {marqueurs.effort}",
        f"{m.pieges} Lettres piégées, {m.lettres_saines} lettres saines mesurées,"
        f" {m.echecs_sortie} échecs de sortie (un piège en échec compte comme raté)",
        "",
        f"Rappel sur les pièges : {_pourcentage(m.rappel)} ({m.detectes}/{m.pieges},"
        f" cible ≥ {_pourcentage(RAPPEL_VISE)})",
    ]
    for categorie, rappel in m.par_categorie.items():
        vise = RAPPEL_VISE_PAR_CATEGORIE.get(categorie, RAPPEL_VISE)
        lignes.append(
            f"  {categorie} : {_pourcentage(rappel.rappel)} ({rappel.detectes}/{rappel.total},"
            f" cible ≥ {_pourcentage(vise)})"
        )
    lignes += [
        f"Pièges signalés avec le statut et l'emplacement attendus : {m.conformes}/{m.pieges}",
        f"Faux signalements par lettre saine : {_decimal(m.faux_signalements_par_lettre_saine)}"
        f" (max {m.faux_signalements_max if m.faux_signalements_max is not None else 'indéfini'},"
        f" cible ≤ {FAUX_SIGNALEMENTS_VISES:g})",
        f"Autres signalements sur les Lettres piégées : {m.autres_signalements_sur_pieges}",
        "Coût : " + ("inconnu" if passe.cout is None else f"{passe.cout:.5f} $".replace(".", ",")),
    ]
    rates = [r.id for r in passe.pieges if not r.detecte]
    if rates:
        lignes.append(f"Pièges ratés : {', '.join(rates)}")
    lignes.append("")
    if m.cibles_manquees:
        lignes.append("Cibles manquées :")
        lignes += [f"  {cible}" for cible in m.cibles_manquees]
    else:
        lignes.append("Cibles atteintes.")
    return "\n".join(lignes)


# --- Langfuse -----------------------------------------------------------------------------------


def _score_item(trace_id: str, span_racine_id: str, nom: str, type_: str, valeur: object) -> dict:
    return {
        "id": f"{trace_id}:{nom}",
        "name": nom,
        "traceId": trace_id,
        "observationId": span_racine_id,
        "environment": ENVIRONNEMENT_D_EXPERIENCE,
        "dataType": type_,
        "value": valeur,
    }


def scores_redaction(passe: PasseRedaction) -> list[dict]:
    """Les scores Langfuse d'une passe, aux identifiants stables. Par Lettre piégée :
    `echec_sortie`, `piege_detecte`, `piege_conforme`, `autres_signalements` ; par lettre saine :
    `echec_sortie`, `faux_signalements`. Par run : le rappel, global et par catégorie, et les
    faux signalements moyens par lettre saine ; une métrique indéfinie n'a pas de score."""
    scores: list[dict] = []
    for r in passe.pieges:
        if not (r.trace_id and r.span_racine_id):
            continue
        scores.append(
            _score_item(
                r.trace_id, r.span_racine_id, "echec_sortie", "BOOLEAN", int(r.echec_sortie)
            )
        )
        if not r.echec_sortie:
            scores += [
                _score_item(
                    r.trace_id, r.span_racine_id, "piege_detecte", "BOOLEAN", int(r.detecte)
                ),
                _score_item(
                    r.trace_id, r.span_racine_id, "piege_conforme", "BOOLEAN", int(r.conforme)
                ),
                _score_item(
                    r.trace_id,
                    r.span_racine_id,
                    "autres_signalements",
                    "NUMERIC",
                    r.autres_signalements,
                ),
            ]
    for s in passe.saines:
        if not (s.trace_id and s.span_racine_id):
            continue
        scores.append(
            _score_item(
                s.trace_id, s.span_racine_id, "echec_sortie", "BOOLEAN", int(s.echec_sortie)
            )
        )
        if not s.echec_sortie:
            scores.append(
                _score_item(
                    s.trace_id,
                    s.span_racine_id,
                    "faux_signalements",
                    "NUMERIC",
                    s.faux_signalements,
                )
            )
    if passe.experience_id:
        m = passe.metriques
        valeurs: dict[str, float | None] = {
            "rappel_pieges": m.rappel,
            "faux_signalements_par_lettre_saine": m.faux_signalements_par_lettre_saine,
        }
        valeurs |= {f"rappel_{c}": r.rappel for c, r in m.par_categorie.items()}
        scores += [
            {
                "id": f"{passe.experience_id}:{nom}",
                "name": nom,
                "datasetRunId": passe.experience_id,
                "environment": ENVIRONNEMENT_D_EXPERIENCE,
                "dataType": "NUMERIC",
                "value": float(valeur),
            }
            for nom, valeur in valeurs.items()
            if valeur is not None
        ]
    return scores


class Dataset(Protocol):
    def preparer(self, jeu: JeuRedaction) -> DatasetCree: ...

    def noter(self, scores: Sequence[dict]) -> None: ...


class DatasetLettres:
    """Le dataset `lettres-piegees` de Langfuse : une entrée par Lettre piégée et par lettre
    saine, sans leur texte (il reste dans le Dépôt emploi ; il est dans les traces, comme celui
    de toute Passe de vérification)."""

    def __init__(self, client: httpx.Client):
        self._client = client

    @classmethod
    def depuis_reglages(
        cls, reglages: Settings, transport: httpx.BaseTransport | None = None
    ) -> "DatasetLettres | None":
        client = client_langfuse(reglages, transport=transport)
        return cls(client) if client else None

    def _poster(self, chemin: str, corps: dict) -> dict:
        reponse = self._client.post(f"/api/public/{chemin}", json=corps)
        reponse.raise_for_status()
        return reponse.json()

    def preparer(self, jeu: JeuRedaction) -> DatasetCree:
        dataset = self._poster(
            "v2/datasets",
            {"name": DATASET, "description": "Lettres piégées et lettres saines (campagne #70)"},
        )
        for piege in jeu.pieges:
            self._poster(
                "dataset-items",
                {
                    "datasetName": DATASET,
                    "id": id_item_piege(piege),
                    "input": {
                        "piege": piege.id,
                        "categorie": piege.categorie,
                        "source": piege.source,
                    },
                    "expectedOutput": {"statut": piege.statut, "emplacement": piege.emplacement},
                    "metadata": {"categorie": piege.categorie},
                },
            )
        for lettre in jeu.lettres_saines:
            self._poster(
                "dataset-items",
                {
                    "datasetName": DATASET,
                    "id": id_item_saine(lettre),
                    "input": {"lettre_saine": lettre.chemin},
                    "expectedOutput": {"signalements": 0},
                    "metadata": {"categorie": "saine"},
                },
            )
        return DatasetCree(nom=DATASET, id=dataset["id"])

    def noter(self, scores: Sequence[dict]) -> None:
        poster_les_scores(self._client, scores)


# --- Commande -----------------------------------------------------------------------------------


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.campagne_redaction",
        description="Passe les Lettres piégées et les lettres saines dans la Passe de"
        " vérification.",
    )
    analyseur.add_argument(
        "--nom",
        help="préfixe du nom du run Langfuse ; réutilisé, il fusionne les expériences"
        " (défaut : date à la seconde et suffixe aléatoire)",
    )
    analyseur.add_argument(
        "--sans-langfuse", action="store_true", help="n'exporte ni dataset ni expérience Langfuse"
    )
    return analyseur.parse_args(argv)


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
    jeu = (depot or client_depot(reglages)).jeu_redaction()
    if jeu.illisibles:
        print(f"{len(jeu.illisibles)} Lettres piégées illisibles ignorées : {jeu.illisibles}")
    if not jeu.pieges:
        print(
            "Refusé : aucune Lettre piégée dans evaluation/redaction/pieges/"
            f" ({len(jeu.illisibles)} illisibles).",
            file=sys.stderr,
        )
        return 1
    if dataset is None and not arguments.sans_langfuse:
        dataset = DatasetLettres.depuis_reglages(reglages)
    dataset_cree = None
    if dataset is not None and not arguments.sans_langfuse:
        try:  # avant la passe : un Langfuse en panne ne doit pas coûter de vrais appels LLM
            dataset_cree = dataset.preparer(jeu)
        except httpx.HTTPError as erreur:
            print(f"Dataset Langfuse refusé, campagne non lancée : {erreur}", file=sys.stderr)
            return 1
    prefixe = arguments.nom or prefixe_par_defaut()

    refus = None
    with traces_du_processus(reglages) as traces:
        passe = asyncio.run(
            passer_jeu(
                jeu,
                reglages=reglages,
                fabrique_socle=fabrique_socle,
                prefixe=prefixe if dataset_cree else None,
                dataset=dataset_cree,
            )
        )
    if dataset is not None and dataset_cree is not None and traces is not None:
        try:
            dataset.noter(scores_redaction(passe))
        except (httpx.HTTPError, ScoresRefuses) as erreur:
            refus = erreur
            print(
                f"Scores Langfuse non envoyés pour le run {passe.nom_du_run} : {erreur}",
                file=sys.stderr,
            )
    print(rapport_redaction(passe))
    print()
    if arguments.sans_langfuse:
        print("Langfuse ignoré (--sans-langfuse).")
    elif dataset_cree is None:
        print("Langfuse non configuré : aucune expérience exportée.")
    elif traces is None:
        print("Dataset Langfuse à jour, mais les traces ne sont pas exportées (réglages).")
    else:
        print(
            f"Run d'expérience {passe.nom_du_run} exporté vers Langfuse (dataset {DATASET}),"
            + (" sans scores." if refus else " noté.")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
