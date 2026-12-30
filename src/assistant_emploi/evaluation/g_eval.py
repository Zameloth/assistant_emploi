"""Le juge G-Eval de la rédaction, pré-filtre calibré (#14, #72).

    python -m assistant_emploi.evaluation.g_eval calibrer
    python -m assistant_emploi.evaluation.g_eval pre-filtrer --ancienne v3 --nouvelle v4

Le juge note chaque rédaction seule (motivation et accroche) sur la grille de
`g_eval_redaction.vN.md`, de 1 à 5 par critère, sans savoir quelle version l'a écrite. Entre deux
rédactions, il préfère celle au total le plus haut ; à total égal, il y a égalité.

`calibrer` lui fait rejouer les Comparaisons à l'aveugle déjà jugées, rapporte la part où il fait
le choix de l'utilisateur, et l'enregistre en base pour cette version du juge (prompt, modèle,
effort, `CLAUDE.md`). `pre-filtrer` fait rédiger quelques Offres go par deux versions de
l'assistant et dit si la nouvelle vaut une Comparaison à l'aveugle ; en dessous de 80 % d'accord,
ou sans calibration, elle refuse avant tout appel LLM. Le juge ne remplace jamais la Comparaison à
l'aveugle, seule à décider d'un changement de version.

Coûte de vrais appels LLM en `LLM_MODE=reel` : à lancer à la main, dans le conteneur `worker`.
"""

import argparse
import asyncio
import hashlib
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Literal, get_args

import httpx
from pydantic import BaseModel, Field
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.settings import ModelSettings
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.config import Effort, Settings
from assistant_emploi.db import get_engine
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.fichiers import OffreLabellisee, VersionComparee
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.campagne_redaction import FabriqueSocle, socle_de_production
from assistant_emploi.evaluation.choix import au_moins_la_moitie
from assistant_emploi.evaluation.comparaison import (
    Version,
    ajouter_les_versions,
    base_jetable,
    cout_des_appels,
    cout_lisible,
    offre_visee,
    offres_a_comparer,
    rediger_la_paire,
    reglages_de_redaction,
    versions_demandees,
)
from assistant_emploi.evaluation.langfuse_campagne import ENVIRONNEMENT_D_EXPERIENCE
from assistant_emploi.evaluation.models import CalibrationGEval
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import Etage, Prompt, SocleLLM, traces_du_processus
from assistant_emploi.llm.balises import baliser
from assistant_emploi.llm.traces import propager_attributs, span_de_tache
from assistant_emploi.redaction.latex import texte_brut
from assistant_emploi.redaction.modeles import offre_balisee

PROMPT = Path(__file__).parent / "prompts" / "g_eval_redaction.v1.md"

ACCORD_VISE = 80
"""En pourcentage : l'accord avec les Comparaisons à l'aveugle qui ouvre le pré-filtre (#14)."""

Preference = Literal["ancienne", "nouvelle", "egalite"]


class Avis(BaseModel):
    raison: str = Field(description="Ce qui décide de la note, passage cité à l'appui.")
    note: int = Field(ge=1, le=5)


class Grille(BaseModel):
    """Les règles de rédaction du `CLAUDE.md` que le code ne vérifie pas, et rien d'autre."""

    element_propre_a_l_entreprise: Avis
    lien_avec_le_profil: Avis
    fil_de_l_optimisation: Avis
    interdits_stylistiques: Avis

    @property
    def total(self) -> int:
        return sum(getattr(self, critere).note for critere in type(self).model_fields)


TOTAL_MAX = 5 * len(Grille.model_fields)


@dataclass(frozen=True)
class Jugement:
    """Les totaux de deux rédactions d'une même Offre ; `None` pour une sortie invalide."""

    ancienne: int | None
    nouvelle: int | None

    @property
    def preference(self) -> Preference | None:
        if self.ancienne is None or self.nouvelle is None:
            return None
        if self.ancienne == self.nouvelle:
            return "egalite"
        return "nouvelle" if self.nouvelle > self.ancienne else "ancienne"

    def __str__(self) -> str:
        ancienne, nouvelle = (
            "sans sortie valable" if total is None else f"{total}/{TOTAL_MAX}"
            for total in (self.ancienne, self.nouvelle)
        )
        return f"ancienne {ancienne}, nouvelle {nouvelle}"


def _variables(claude_md: str) -> dict[str, str]:
    return {"claude_md": claude_md.strip()}


def _empreinte(juge: Version, claude_md: str) -> str:
    """L'empreinte des instructions rendues : un interdit ajouté au `CLAUDE.md` change le juge."""
    return hashlib.sha256(juge.prompt.rendre(**_variables(claude_md)).encode()).hexdigest()


class JugeGEval:
    def __init__(self, socle: SocleLLM, version: Version, claude_md: str):
        prompt, modele, _ = version.marque
        self._agent = socle.agent(
            version.prompt,
            etage=Etage.REDACTION,
            output_type=Grille,
            variables=_variables(claude_md),
            cache_prefixe=True,  # le même préfixe pour toute la commande
            model_settings=ModelSettings(temperature=0),
        )
        self._attributs = {
            "langfuse.environment": ENVIRONNEMENT_D_EXPERIENCE,
            "langfuse.trace.tags": ["g-eval", f"modele:{modele}", f"prompt:{prompt}"],
        }

    async def comparer(
        self, offre: OffreLabellisee, ancienne: VersionComparee, nouvelle: VersionComparee
    ) -> Jugement:
        return Jugement(await self._total(offre, ancienne), await self._total(offre, nouvelle))

    async def _total(self, offre: OffreLabellisee, redaction: VersionComparee) -> int | None:
        textes = (
            f"[motivation]\n{texte_brut(redaction.motivation)}\n\n"
            f"[accroche du CV]\n{texte_brut(redaction.accroche)}"
        )
        offre_lue = offre_balisee(offre_visee(offre), "(Texte complet indisponible.)")
        message = f"{offre_lue}\n\n{baliser('textes', textes)}"
        with span_de_tache("g_eval") as span, propager_attributs(span, self._attributs):
            try:
                return (await self._agent.run(message)).output.total
            except UnexpectedModelBehavior:
                return None


# --- Calibration --------------------------------------------------------------------------------


def _pourcentage(accords: int, comparaisons: int) -> str:
    return f"{100 * accords / comparaisons:.1f} % ({accords}/{comparaisons})".replace(".", ",")


def _assez_d_accord(calibration: CalibrationGEval) -> bool:
    return 100 * calibration.accords >= ACCORD_VISE * calibration.comparaisons


def calibrer(
    juge: Version,
    *,
    depot: Depot,
    engine: Engine,
    horloge: Horloge,
    fabrique_socle: FabriqueSocle,
) -> int:
    lus = depot.choix_de_comparaison()
    offres = {o.id: o for o in depot.golden_set().offres if o.texte.strip()}
    jouables = [c for c in lus.choix if c.offre in offres]
    if not jouables:
        print(
            "Refusé : aucune Comparaison à l'aveugle jugée, dont l'Offre soit au golden set.",
            file=sys.stderr,
        )
        return 1
    print(f"Juge G-Eval : {juge}\n{len(jouables)} Comparaisons à l'aveugle à rejouer")

    claude_md = depot.jeu_redaction().claude_md

    async def rejouer(socle: SocleLLM) -> list[Jugement]:
        g_eval = JugeGEval(socle, juge, claude_md)
        return [await g_eval.comparer(offres[c.offre], c.ancienne, c.nouvelle) for c in jouables]

    with base_jetable() as jetable:
        try:
            jugements = asyncio.run(rejouer(fabrique_socle(jetable, juge.reglages)))
        except (ModelAPIError, httpx.HTTPError) as erreur:
            print(cout_lisible(cout_des_appels(jetable)))
            print(f"Calibration interrompue, rien d'enregistré : {erreur}", file=sys.stderr)
            return 1
        cout = cout_des_appels(jetable)

    prompt, modele, effort = juge.marque
    paires = list(zip(jouables, jugements, strict=True))
    calibration = CalibrationGEval(
        prompt=prompt,
        modele=modele,
        effort=effort,
        empreinte=_empreinte(juge, claude_md),
        comparaisons=len(paires),
        accords=sum(j.preference == c.choix for c, j in paires),
        calibree_le=horloge.maintenant().astimezone(UTC),
    )
    accord = _pourcentage(calibration.accords, calibration.comparaisons)
    print(f"Accord avec les Comparaisons à l'aveugle : {accord}, cible ≥ {ACCORD_VISE} %")
    for choix, jugement in paires:
        if jugement.preference != choix.choix:
            print(
                f"  désaccord {choix.id} : l'utilisateur {choix.choix},"
                f" G-Eval {jugement.preference or 'sans sortie valable'}"
            )
    ecartees = [c.id for c in lus.choix if c.offre not in offres]
    if ecartees:
        print(f"Écartées, Offre absente du golden set : {', '.join(ecartees)}")
    if lus.illisibles:
        print(f"Fichiers illisibles, ignorés : {', '.join(lus.illisibles)}")
    print(
        "G-Eval peut servir de pré-filtre."
        if _assez_d_accord(calibration)
        else "G-Eval ne peut pas servir de pré-filtre."
    )
    print(cout_lisible(cout))
    with Session(engine) as session, session.begin():
        session.add(calibration)
    return 0


# --- Pré-filtre ---------------------------------------------------------------------------------


def _derniere_calibration(juge: Version, claude_md: str, engine: Engine) -> CalibrationGEval | None:
    prompt, modele, effort = juge.marque
    empreinte = _empreinte(juge, claude_md)
    with Session(engine) as session:
        return session.scalar(
            select(CalibrationGEval)
            .filter_by(prompt=prompt, modele=modele, effort=effort, empreinte=empreinte)
            .order_by(CalibrationGEval.id.desc())
            .limit(1)
        )


def _refus(juge: Version, calibration: CalibrationGEval | None) -> str | None:
    """Pourquoi ce juge ne peut pas servir de pré-filtre, ou `None` s'il le peut."""
    if calibration is None:
        return (
            f"ce juge G-Eval n'est pas calibré avec le `CLAUDE.md` actuel ({juge}) :"
            " lancer `calibrer` d'abord."
        )
    accord = _pourcentage(calibration.accords, calibration.comparaisons)
    if not _assez_d_accord(calibration):
        return (
            f"accord de {accord} avec les Comparaisons à l'aveugle, il en faut au moins"
            f" {ACCORD_VISE} % ({juge})."
        )
    return None


def pre_filtrer(
    juge: Version,
    ancienne: Version,
    nouvelle: Version,
    nb_offres: int,
    *,
    depot: Depot,
    engine: Engine,
    horloge: Horloge,
    fabrique_socle: FabriqueSocle,
) -> int:
    claude_md = depot.jeu_redaction().claude_md
    calibration = _derniere_calibration(juge, claude_md, engine)
    if refus := _refus(juge, calibration):
        print(f"Refusé : {refus}", file=sys.stderr)
        return 1
    accord = _pourcentage(calibration.accords, calibration.comparaisons)
    print(f"Juge G-Eval : {juge}\n  accord avec les Comparaisons à l'aveugle : {accord}")
    tirage = horloge.maintenant().isoformat()
    offres = offres_a_comparer(depot.golden_set().offres, tirage, nb_offres)
    if not offres:
        print("Refusé : aucune Offre go au texte complet dans le golden set.", file=sys.stderr)
        return 1
    print(f"{len(offres)} Offres\n  ancienne : {ancienne}\n  nouvelle : {nouvelle}")

    async def juger(jetable: Engine) -> list[Preference | None]:
        g_eval = JugeGEval(fabrique_socle(jetable, juge.reglages), juge, claude_md)
        socles = [fabrique_socle(jetable, v.reglages) for v in (ancienne, nouvelle)]
        preferences: list[Preference | None] = []
        for offre in offres:
            paire = await rediger_la_paire((ancienne, nouvelle), socles, depot, offre, horloge)
            if paire is None:
                print(f"  {offre.id} : sans rédaction complète")
                preferences.append(None)
                continue
            jugement = await g_eval.comparer(offre, *paire)
            preferences.append(jugement.preference)
            print(f"  {offre.id} : {jugement}")
        return preferences

    with base_jetable() as jetable:
        try:
            preferences = asyncio.run(juger(jetable))
        except (ModelAPIError, httpx.HTTPError) as erreur:
            print(f"Pré-filtre interrompu, sans avis : {erreur}", file=sys.stderr)
            return 1
        finally:
            print(cout_lisible(cout_des_appels(jetable)))

    gagnees, nulles, perdues, manquantes = (
        preferences.count(p) for p in ("nouvelle", "egalite", "ancienne", None)
    )
    print(
        f"{gagnees} pour la nouvelle, {nulles} égalité, {perdues} pour l'ancienne,"
        f" {manquantes} sans jugement"
    )
    avis = au_moins_la_moitie(gagnees + nulles, perdues, manquantes)
    if avis is None:
        print("Pré-filtre sans avis : les Offres sans jugement pourraient le renverser.")
        return 1
    print(
        "La nouvelle version vaut une Comparaison à l'aveugle (`make comparaison`), qui décide."
        if avis
        else "La nouvelle version est à retravailler avant une Comparaison à l'aveugle."
    )
    return 0


# --- Commande -----------------------------------------------------------------------------------


def _arguments(
    argv: Sequence[str] | None, reglages: Settings
) -> tuple[argparse.Namespace, Version, tuple[Version, Version] | None]:
    """Les options, le juge, et les deux versions à comparer (pré-filtre seulement)."""
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.g_eval",
        description="Le juge G-Eval de la rédaction : sa calibration, et le pré-filtre.",
    )
    commandes = analyseur.add_subparsers(dest="commande", required=True)
    calibration = commandes.add_parser(
        "calibrer", help="mesurer l'accord du juge avec les Comparaisons à l'aveugle"
    )
    pre_filtre = commandes.add_parser(
        "pre-filtrer", help="faire juger deux versions de l'assistant avant une Comparaison"
    )
    ajouter_les_versions(pre_filtre)
    for commande in (calibration, pre_filtre):
        commande.add_argument(
            "--modele-juge", help="modele ou modele@hebergeur (défaut : celui de la rédaction)"
        )
        commande.add_argument("--effort-juge", choices=get_args(Effort))
    arguments = analyseur.parse_args(argv)
    comparees = (
        versions_demandees(pre_filtre, arguments, reglages)
        if arguments.commande == "pre-filtrer"
        else None
    )
    try:
        reglages_du_juge = reglages_de_redaction(
            reglages, arguments.modele_juge, arguments.effort_juge
        )
    except ValueError as erreur:
        analyseur.error(str(erreur))
    return arguments, Version(Prompt.charger(PROMPT), reglages_du_juge), comparees


def main(
    argv: Sequence[str] | None = None,
    *,
    reglages: Settings | None = None,
    depot: Depot | None = None,
    engine: Engine | None = None,
    horloge: Horloge | None = None,
    fabrique_socle: FabriqueSocle = socle_de_production,
) -> int:
    reglages = reglages or Settings()
    arguments, juge, comparees = _arguments(argv, reglages)
    ports = {
        "depot": depot or client_depot(reglages),
        "engine": engine or get_engine(),
        "horloge": horloge or HorlogeReelle(),
        "fabrique_socle": fabrique_socle,
    }
    with traces_du_processus(reglages):
        if comparees is None:
            return calibrer(juge, **ports)
        return pre_filtrer(juge, *comparees, arguments.offres, **ports)


if __name__ == "__main__":
    raise SystemExit(main())
