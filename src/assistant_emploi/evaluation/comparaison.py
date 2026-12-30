"""Préparer une série de Comparaisons à l'aveugle (#14, #71) : `make comparaison`.

    python -m assistant_emploi.evaluation.comparaison --ancienne v3 --nouvelle v4
    python -m assistant_emploi.evaluation.comparaison --modele-nouvelle anthropic/claude-opus-5.6

Deux versions de l'assistant (prompt, modèle ou effort de raisonnement) rédigent la motivation et
l'accroche d'une dizaine d'Offres go du golden set, tirées au sort parmi celles au texte complet.
Les paires sont rangées en base dans un ordre aléatoire ; l'utilisateur les juge dans l'onglet
Labels, mode Comparaison (`evaluation.choix`). Rien n'est écrit dans le Dépôt emploi, et les
appels LLM sont journalisés dans une base jetable, comme pour les campagnes.

Une version de prompt est un fichier `redaction_dossier.vN.md` : garder l'ancien à côté du nouveau
le temps de la série. Coûte de vrais appels LLM en `LLM_MODE=reel` : à lancer à la main, dans le
conteneur `worker`.
"""

import argparse
import asyncio
import random
import re
import secrets
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC
from decimal import Decimal
from pathlib import Path
from typing import get_args

import httpx
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior, UsageLimitExceeded
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session

from assistant_emploi import models  # noqa: F401  (toutes les tables : base jetable)
from assistant_emploi.config import Effort, Settings
from assistant_emploi.db import Base, get_engine
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.fichiers import OffreLabellisee, VersionComparee
from assistant_emploi.depot.port import Depot
from assistant_emploi.evaluation.campagne import separer_hebergeur
from assistant_emploi.evaluation.campagne_redaction import FabriqueSocle, socle_de_production
from assistant_emploi.evaluation.langfuse_campagne import ENVIRONNEMENT_D_EXPERIENCE
from assistant_emploi.evaluation.marqueurs import avec_hebergeur
from assistant_emploi.evaluation.models import Comparaison
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import JournalCouts, Prompt, SocleLLM, traces_du_processus
from assistant_emploi.llm.traces import propager_attributs, span_de_tache
from assistant_emploi.redaction.generation import DOSSIER_PROMPTS, PROMPT_PAR_DEFAUT
from assistant_emploi.redaction.hors_depot import rediger_hors_depot
from assistant_emploi.redaction.modeles import OffreVisee
from assistant_emploi.texte import detecter_langue

NB_OFFRES = 10
"""« Une dizaine d'Offres » (#14)."""

_SERIE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True)
class Version:
    """Une version de l'assistant : son prompt de rédaction et les réglages de son modèle."""

    prompt: Prompt
    reglages: Settings

    @property
    def modele(self) -> str:
        return avec_hebergeur(
            self.reglages.llm_modele_redaction, self.reglages.llm_fournisseurs_redaction
        )

    @property
    def marque(self) -> tuple[str, str, str]:
        return self.prompt.version, self.modele, self.reglages.llm_effort_redaction

    def __str__(self) -> str:
        prompt, modele, effort = self.marque
        return f"prompt {prompt}, modèle {modele}, effort {effort}"


def _version(
    base: Settings, prompt: str | None, modele: str | None, effort: Effort | None
) -> Version:
    """La version demandée ; ce qui n'est pas précisé est celui de la production. Un modèle
    précisé quitte le routage du worker, et son hébergeur imposé coupe le repli."""
    changements: dict[str, object] = {}
    if modele is not None:
        nom, hebergeur = separer_hebergeur(modele)
        changements["llm_modele_redaction"] = nom
        changements["llm_fournisseurs_redaction"] = [hebergeur] if hebergeur else None
        if hebergeur:
            changements["llm_fournisseurs_repli"] = False
    if effort is not None:
        changements["llm_effort_redaction"] = effort
    chemin = DOSSIER_PROMPTS / f"redaction_dossier.{prompt}.md" if prompt else PROMPT_PAR_DEFAUT
    return Version(Prompt.charger(chemin), base.model_copy(update=changements))


def offres_a_comparer(
    offres: Sequence[OffreLabellisee], serie: str, nb: int
) -> list[OffreLabellisee]:
    """`nb` Offres go au texte complet, tirées au sort (la série est la graine)."""
    go = [o for o in offres if o.label.valeur == "go" and o.texte.strip() and not o.texte_partiel]
    return random.Random(serie).sample(go, min(nb, len(go)))


async def _rediger(
    version: Version, socle: SocleLLM, depot: Depot, offre: OffreLabellisee, horloge: Horloge
) -> VersionComparee | None:
    """Ce que la version rédige pour l'Offre, ou `None` si elle n'a rendu ni motivation, ni
    accroche, ni sortie valable."""
    prompt, modele, effort = version.marque
    visee = OffreVisee(
        entreprise=offre.entreprise,
        intitule=offre.intitule,
        ville=offre.lieu,
        langue=detecter_langue(offre.texte) or "fr",
        texte=offre.texte,
    )
    attributs = {
        "langfuse.environment": ENVIRONNEMENT_D_EXPERIENCE,
        "langfuse.trace.tags": ["comparaison-redaction", f"modele:{modele}", f"prompt:{prompt}"],
    }
    with span_de_tache("comparaison_redaction") as span, propager_attributs(span, attributs):
        try:
            jet = await rediger_hors_depot(
                socle, version.prompt, depot, visee, horloge.aujourd_hui()
            )
        except (UnexpectedModelBehavior, UsageLimitExceeded):  # la seconde : un agent en boucle
            return None
    if not jet.motivation or not jet.cvaccroche:
        return None
    return VersionComparee(
        prompt=prompt,
        modele=modele,
        effort=effort,
        motivation=jet.motivation,
        accroche=jet.cvaccroche,
    )


@dataclass
class Preparation:
    pretes: int = 0
    ecartees: list[str] = field(default_factory=list)
    panne: Exception | None = None
    cout: Decimal | None = None


async def preparer(
    offres: Sequence[OffreLabellisee],
    ancienne: Version,
    nouvelle: Version,
    *,
    serie: str,
    depot: Depot,
    engine: Engine,
    horloge: Horloge,
    fabrique_socle: FabriqueSocle = socle_de_production,
) -> Preparation:
    """Rédige chaque Offre par les deux versions et range la paire aussitôt : une panne du
    fournisseur arrête la série sans perdre les paires déjà payées."""
    resultat = Preparation()
    with tempfile.TemporaryDirectory() as dossier:
        jetable = create_engine(f"sqlite:///{Path(dossier) / 'comparaison.db'}")
        Base.metadata.create_all(jetable)
        try:
            socles = [fabrique_socle(jetable, v.reglages) for v in (ancienne, nouvelle)]
            for offre in offres:
                textes = [
                    await _rediger(version, socle, depot, offre, horloge)
                    for version, socle in zip((ancienne, nouvelle), socles, strict=True)
                ]
                if None in textes:
                    resultat.ecartees.append(offre.id)
                    continue
                with Session(engine) as session, session.begin():
                    session.add(
                        Comparaison(
                            serie=serie,
                            prevues=len(offres),
                            id_golden=offre.id,
                            entreprise=offre.entreprise,
                            intitule=offre.intitule,
                            lieu=offre.lieu,
                            texte=offre.texte,
                            ancienne=textes[0].model_dump(),
                            nouvelle=textes[1].model_dump(),
                            nouvelle_en=secrets.choice(("a", "b")),
                            preparee_le=horloge.maintenant().astimezone(UTC),
                        )
                    )
                resultat.pretes += 1
        except (ModelAPIError, httpx.HTTPError) as erreur:
            resultat.panne = erreur
        finally:
            totaux = JournalCouts(jetable).totaux_par_etage_et_jour()
            if any(t.appels > t.appels_sans_cout for t in totaux):
                resultat.cout = sum((t.cout for t in totaux), Decimal(0))
            jetable.dispose()
    return resultat


# --- Commande -----------------------------------------------------------------------------------


def _arguments(
    argv: Sequence[str] | None, reglages: Settings, serie_par_defaut: str
) -> tuple[argparse.Namespace, Version, Version]:
    analyseur = argparse.ArgumentParser(
        prog="python -m assistant_emploi.evaluation.comparaison",
        description="Prépare une série de Comparaisons à l'aveugle entre deux versions de"
        " l'assistant, à juger dans l'onglet Labels.",
    )
    for nom in ("ancienne", "nouvelle"):
        analyseur.add_argument(f"--{nom}", metavar="vN", help="version du prompt (défaut : actuel)")
        analyseur.add_argument(
            f"--modele-{nom}", help="modele ou modele@hebergeur (défaut : actuel)"
        )
        analyseur.add_argument(f"--effort-{nom}", choices=get_args(Effort))
    analyseur.add_argument("--offres", type=int, default=NB_OFFRES, help="nombre d'Offres go")
    analyseur.add_argument("--serie", default=serie_par_defaut, help="nom unique de la série")
    arguments = analyseur.parse_args(argv)
    if arguments.offres < 1:
        analyseur.error("--offres : au moins 1")
    if not _SERIE.fullmatch(arguments.serie):
        analyseur.error("--serie : lettres, chiffres, « - » et « _ » seulement, 64 au plus")
    try:
        ancienne = _version(
            reglages, arguments.ancienne, arguments.modele_ancienne, arguments.effort_ancienne
        )
        nouvelle = _version(
            reglages, arguments.nouvelle, arguments.modele_nouvelle, arguments.effort_nouvelle
        )
    except (OSError, ValueError) as erreur:
        analyseur.error(str(erreur))
    if ancienne.marque == nouvelle.marque:
        analyseur.error(f"les deux versions sont identiques ({ancienne})")
    return arguments, ancienne, nouvelle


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
    horloge = horloge or HorlogeReelle()
    par_defaut = horloge.maintenant().strftime("%Y%m%d-%H%M%S")
    arguments, ancienne, nouvelle = _arguments(argv, reglages, par_defaut)
    engine = engine or get_engine()
    serie = arguments.serie
    with Session(engine) as session:
        if session.scalar(select(Comparaison.id).where(Comparaison.serie == serie).limit(1)):
            print(f"Refusé : la série {serie} existe déjà.", file=sys.stderr)
            return 1
    depot = depot or client_depot(reglages)
    offres = offres_a_comparer(depot.golden_set().offres, serie, arguments.offres)
    if not offres:
        print("Refusé : aucune Offre go au texte complet dans le golden set.", file=sys.stderr)
        return 1
    print(f"Série {serie} : {len(offres)} Offres\n  ancienne : {ancienne}\n  nouvelle : {nouvelle}")
    with traces_du_processus(reglages):
        resultat = asyncio.run(
            preparer(
                offres,
                ancienne,
                nouvelle,
                serie=serie,
                depot=depot,
                engine=engine,
                horloge=horloge,
                fabrique_socle=fabrique_socle,
            )
        )
    if resultat.ecartees:
        print(f"Écartées, faute de rédaction complète : {', '.join(resultat.ecartees)}")
    print(f"{resultat.pretes} Comparaisons prêtes dans l'onglet Labels, mode Comparaison.")
    cout = "inconnu" if resultat.cout is None else f"{resultat.cout:.5f} $".replace(".", ",")
    print(f"Coût : {cout}")
    if resultat.panne:
        print(f"Série interrompue : {resultat.panne}", file=sys.stderr)
    return 1 if resultat.panne or not resultat.pretes else 0


if __name__ == "__main__":
    raise SystemExit(main())
