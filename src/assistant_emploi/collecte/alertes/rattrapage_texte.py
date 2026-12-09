"""Commande ponctuelle de rattrapage du texte des Offres d'alerte LinkedIn (#105).

    python -m assistant_emploi.collecte.alertes.rattrapage_texte [--dry-run]

Avant #105, une Offre d'alerte LinkedIn n'avait aucun texte : son Pré-tri et son Adéquation se sont
faits sur son seul résumé. La commande remet en file, dans la base de l'environnement
(`DATABASE_URL`), la réévaluation de ces Offres, celles du golden set en premier ; le worker lit
alors la page de chacune (une tentative, et un délai entre deux), rejoue le Pré-tri sur ce texte et
enregistre une nouvelle Adéquation à côté de l'ancienne. Y compris pour une Offre éliminée au
Pré-tri : sans cela, la présence du texte trahirait l'étape d'une Offre à l'aveugle (#103).

Idempotente : une Offre déjà en file n'y est pas remise, et une Offre qui a son texte sort du lot.
Un seul essai par Offre : celle dont la lecture a été refusée une fois n'est plus reprise (elle est
comptée à part). Une Offre d'alerte à l'aveugle le reste : sa réévaluation n'envoie aucune
notification, et son Adéquation ne s'affiche qu'après le Label. `--dry-run` n'affiche que des
effectifs et n'écrit rien, ni en base ni en file. La commande refuse de tourner si
`LINKEDIN_LECTURE` est faux.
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
    nb_golden: int
    nb_aveugle: int
    nb_essayees: int
    """Les Offres sans texte dont la lecture a déjà été refusée : non reprises."""

    @property
    def total(self) -> int:
        return len(self.offres)


def offres_a_rattraper(engine: Engine) -> Lot:
    """Les Offres d'alerte LinkedIn déjà évaluées et sans aucun texte, éliminées au Pré-tri
    comprises, dont aucune lecture n'a été refusée."""
    with Session(engine) as session:
        apparitions = list(
            session.scalars(
                select(Apparition).where(
                    Apparition.offre_id.in_(
                        select(Apparition.offre_id).where(
                            Apparition.source == SOURCE, Apparition.message_releve_id.is_not(None)
                        )
                    )
                )
            )
        )
        evaluees = set(
            session.scalars(select(Adequation.offre_id).where(Adequation.etape == "terminee"))
        )
        avec_texte = {a.offre_id for a in apparitions if (a.texte or "").strip()}
        essayees = {a.offre_id for a in apparitions if a.lecture_texte_echouee_le is not None}
        sans_texte = {a.offre_id for a in apparitions} & evaluees - avec_texte
        a_reprendre = sorted(sans_texte - essayees)
        du_golden = set(
            session.scalars(
                select(OffreGolden.offre_id).where(OffreGolden.offre_id.in_(a_reprendre))
            )
        )
        aveugles = a_l_aveugle(session, a_reprendre)
    offres = sorted(a_reprendre, key=lambda offre_id: (offre_id not in du_golden, offre_id))
    return Lot(
        offres,
        nb_golden=len(du_golden),
        nb_aveugle=len(aveugles),
        nb_essayees=len(sans_texte & essayees),
    )


def main(
    argv: list[str] | None = None,
    *,
    engine: Engine | None = None,
    job_queue: App | None = None,
    reglages: Settings | None = None,
) -> int:
    parseur = argparse.ArgumentParser(prog="rattrapage_texte", description=__doc__.split("\n")[0])
    parseur.add_argument("--dry-run", action="store_true", help="n'affiche que les effectifs")
    arguments = parseur.parse_args(argv)
    reglages = reglages or Settings()
    if not reglages.linkedin_lecture:
        print("La lecture LinkedIn est coupée (LINKEDIN_LECTURE=false) : rien à rattraper.")
        return 1
    lot = offres_a_rattraper(engine or get_engine())
    if lot.nb_essayees:
        pluriel = "s" if lot.nb_essayees > 1 else ""
        essayees = (
            f"{lot.nb_essayees} Offre{pluriel} déjà essayée{pluriel} sans succès, "
            f"non reprise{pluriel}."
        )
    else:
        essayees = ""
    if not lot.total:
        print(" ".join(["Aucune Offre d'alerte LinkedIn évaluée sans texte.", essayees]).strip())
        return 0
    print(
        f"{lot.total} Offres d'alerte LinkedIn évaluées sans texte "
        f"(dont {lot.nb_golden} du golden set, {lot.nb_aveugle} à l'aveugle). {essayees}".strip()
    )
    if arguments.dry_run:
        print("Dry-run : rien n'est mis en file.")
        return 0
    file = job_queue or job_queue_depuis_url(reglages.database_url)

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
