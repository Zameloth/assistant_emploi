"""Commande ponctuelle de rattrapage du texte des Offres d'alerte LinkedIn (#105).

    python -m assistant_emploi.collecte.alertes.rattrapage_texte [--dry-run]

Avant #105, une Offre d'alerte LinkedIn n'avait aucun texte : son Adéquation a été faite sur son
seul résumé (`texte_complet` faux). La commande remet en file, dans la base de l'environnement
(`DATABASE_URL`), la réévaluation de ces Offres, celles du golden set en premier ; le worker lit
alors la page publique de chacune (au plus une lecture, et un délai entre deux) et enregistre une
nouvelle Adéquation à côté de l'ancienne.

Idempotente : une Offre déjà en file n'y est pas remise, et une Offre dont la dernière Adéquation a
son texte complet sort du lot. Une Offre dont la lecture est refusée y reste, pour un prochain
passage. Une Offre d'alerte à l'aveugle le reste : sa réévaluation n'envoie aucune notification,
et son Adéquation ne s'affiche qu'après le Label. `--dry-run` n'affiche que des effectifs et n'écrit
rien, ni en base ni en file.
"""

import argparse
import asyncio
from dataclasses import dataclass

from procrastinate import App
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.linkedin_texte import SOURCE
from assistant_emploi.collecte.models import Apparition
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.evaluation.alerte_aveugle import a_l_aveugle
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.travaux import job_queue_depuis_url, mettre_en_file_adequation


@dataclass(frozen=True)
class Lot:
    offres: list[int]
    """Les Offres à rattraper, celles du golden set d'abord, puis par identifiant."""
    golden: int
    aveugle: int

    @property
    def total(self) -> int:
        return len(self.offres)


def offres_a_rattraper(engine: Engine) -> Lot:
    """Les Offres d'alerte LinkedIn dont la dernière Adéquation terminée n'a pas son texte
    complet (`texte_complet` faux : une Offre éliminée au Pré-tri n'a pas été évaluée sur un
    résumé, elle n'en fait pas partie)."""
    with Session(engine) as session:
        candidates = list(
            session.scalars(
                select(Apparition.offre_id)
                .where(Apparition.source == SOURCE, Apparition.message_releve_id.is_not(None))
                .distinct()
            )
        )
        terminees = session.execute(
            select(Adequation.offre_id, Adequation.texte_complet)
            .where(Adequation.offre_id.in_(candidates), Adequation.etape == "terminee")
            .order_by(Adequation.evaluee_le, Adequation.id)
        )
        derniere = {offre_id: texte for offre_id, texte in terminees}  # la plus récente l'emporte
        sans_texte = [offre_id for offre_id, texte in derniere.items() if texte is False]
        du_golden = set(
            session.scalars(
                select(OffreGolden.offre_id).where(OffreGolden.offre_id.in_(sans_texte))
            )
        )
        aveugles = a_l_aveugle(session, sans_texte)
    offres = sorted(sans_texte, key=lambda offre_id: (offre_id not in du_golden, offre_id))
    return Lot(offres, golden=len(du_golden), aveugle=len(aveugles))


def main(
    argv: list[str] | None = None, *, engine: Engine | None = None, job_queue: App | None = None
) -> int:
    parseur = argparse.ArgumentParser(prog="rattrapage_texte", description=__doc__.split("\n")[0])
    parseur.add_argument("--dry-run", action="store_true", help="n'affiche que les effectifs")
    arguments = parseur.parse_args(argv)
    lot = offres_a_rattraper(engine or get_engine())
    if not lot.total:
        print("Aucune Offre d'alerte LinkedIn évaluée sans texte complet.")
        return 0
    print(
        f"{lot.total} Offres d'alerte LinkedIn évaluées sans texte complet "
        f"(dont {lot.golden} du golden set, {lot.aveugle} à l'aveugle)."
    )
    if arguments.dry_run:
        print("Dry-run : rien n'est mis en file.")
        return 0
    file = job_queue or job_queue_depuis_url(Settings().database_url)

    async def mettre_en_file() -> int:
        async with file.open_async():
            mises = [
                await mettre_en_file_adequation(file, offre_id, reevaluer=True)
                for offre_id in lot.offres
            ]
        return sum(1 for travail in mises if travail is not None)

    nouvelles = asyncio.run(mettre_en_file())
    print(f"{nouvelles} Adéquations mises en file ({lot.total - nouvelles} y attendaient déjà).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
