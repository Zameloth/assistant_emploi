"""Commande ponctuelle de rattrapage du texte des Offres d'alerte LinkedIn (#105).

    python -m assistant_emploi.collecte.alertes.rattrapage_texte [--dry-run]

Avant #105, une Offre d'alerte LinkedIn n'avait aucun texte : son Pré-tri et son Adéquation se sont
faits sur son seul résumé. La commande lit d'abord la page de chacune de ces Offres (celles du
golden set en premier), **sans LLM**, directement dans son processus et non par la file : elle
pose le texte lu sur l'Apparition, puis met en file la réévaluation de cette seule Offre
(`reevaluer=True`, qui enregistre une nouvelle Adéquation à côté de l'ancienne). Une Offre dont la
lecture échoue ne met rien en file et ne paie aucune Adéquation : un refus passager (429, 999,
5xx, réseau, page servie sans description : peut-être un défi anti-robot) la laisse reprenable au
passage suivant, un refus définitif (404, 410, redirection vers la page de connexion) la marque et
elle n'est plus reprise. Une Offre réellement sans description est donc relue à chaque passage,
sans LLM. Après 5 refus passagers d'affilée (`--arret-apres N`), la commande s'arrête, dit combien
d'Offres restent à lire et sort avec le code 2 ; un succès ou un refus définitif remet le compte à
zéro. Y compris pour une Offre éliminée au
Pré-tri : sans cela, la présence du texte trahirait l'étape d'une Offre à l'aveugle (#103).

Le délai de `LINKEDIN_DELAI_LECTURES` (30 s) sépare deux requêtes : le rattrapage de N Offres dure
au moins N x 30 s, et une lecture qui se replie sur `/jobs/view` en prend le double. Lire dans la
commande évite d'occuper la file `default`, que procrastinate sert avec une concurrence de 1 :
seules les réévaluations y passent, une à la fois, et elles ne relisent rien (le texte est
posé). À surveiller malgré tout : une réévaluation (Pré-tri et Adéquation, plusieurs dizaines
de secondes de LLM) retarde les autres travaux de la file.

Idempotente : une Offre qui a son texte sort du lot, donc n'est réévaluée qu'une fois, quand son
texte arrive. Une Offre d'alerte à l'aveugle le reste : sa réévaluation n'envoie aucune
notification, et son Adéquation ne s'affiche qu'après le Label. `--dry-run` n'affiche que des
effectifs : il ne lit rien et n'écrit rien, ni en base ni en file. La commande refuse de tourner
si `LINKEDIN_LECTURE` est faux.
"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import UTC

from procrastinate import App
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.linkedin_texte import (
    SOURCE,
    LectureLinkedInRefusee,
    PagesLinkedIn,
    PagesLinkedInHttp,
    apparition_a_lire,
    appliquer_texte_linkedin,
    noter_lecture_echouee,
)
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.evaluation.alerte_aveugle import a_l_aveugle
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.travaux import job_queue_depuis_url, mettre_en_file_adequation

ARRET_APRES_REFUS_PASSAGERS = 5
"""Le nombre de refus passagers d'affilée après lequel la commande s'arrête."""


@dataclass(frozen=True)
class Lot:
    offres: list[int]
    """Les Offres à rattraper, celles du golden set d'abord, puis par identifiant."""
    nb_golden: int
    nb_aveugle: int
    nb_en_echec: int
    """Les Offres sans texte dont la lecture a déjà été refusée pour de bon : non reprises."""

    @property
    def total(self) -> int:
        return len(self.offres)


def offres_a_rattraper(engine: Engine) -> Lot:
    """Les Offres d'alerte LinkedIn déjà évaluées et sans aucun texte, éliminées au Pré-tri
    comprises, dont aucune lecture n'a été refusée pour de bon."""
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
        nb_en_echec=len(sans_texte & essayees),
    )


def main(
    argv: list[str] | None = None,
    *,
    engine: Engine | None = None,
    job_queue: App | None = None,
    reglages: Settings | None = None,
    pages: PagesLinkedIn | None = None,
    horloge: Horloge | None = None,
) -> int:
    parseur = argparse.ArgumentParser(prog="rattrapage_texte", description=__doc__.split("\n")[0])
    parseur.add_argument("--dry-run", action="store_true", help="n'affiche que les effectifs")
    parseur.add_argument(
        "--arret-apres",
        type=int,
        default=ARRET_APRES_REFUS_PASSAGERS,
        metavar="N",
        help="s'arrête après N refus passagers d'affilée (code 2), LinkedIn bloquant sans doute",
    )
    arguments = parseur.parse_args(argv)
    reglages = reglages or Settings()
    if not reglages.linkedin_lecture:
        print("La lecture LinkedIn est coupée (LINKEDIN_LECTURE=false) : rien à rattraper.")
        return 1
    engine = engine or get_engine()
    lot = offres_a_rattraper(engine)
    en_echec = (
        f"{lot.nb_en_echec} Offre{'s' if lot.nb_en_echec > 1 else ''} déjà en échec définitif, "
        f"non reprise{'s' if lot.nb_en_echec > 1 else ''}."
        if lot.nb_en_echec
        else ""
    )
    if not lot.total:
        print(
            " ".join(
                ["Aucune Offre d'alerte LinkedIn évaluée sans texte à lire.", en_echec]
            ).strip()
        )
        return 0
    print(
        f"{lot.total} Offres à lire, d'alerte LinkedIn évaluées sans texte "
        f"(dont {lot.nb_golden} du golden set, {lot.nb_aveugle} à l'aveugle). {en_echec}".strip()
    )
    if arguments.dry_run:
        print("Dry-run : rien n'est lu ni mis en file.")
        return 0
    pages = pages or PagesLinkedInHttp.pour_linkedin(delai=reglages.linkedin_delai_lectures)
    file = job_queue or job_queue_depuis_url(reglages.database_url)
    bilan = asyncio.run(
        _rattraper(engine, lot, pages, file, horloge or HorlogeReelle(), arguments.arret_apres)
    )
    print(
        f"{bilan.mises_en_file} Offres lues et mises en file pour réévaluation "
        f"({bilan.y_attendaient} y attendaient déjà) ; {bilan.passagers} refus passagers "
        f"(reprenables), {bilan.definitifs} refus définitifs (marquées)."
    )
    if bilan.restantes:
        print(
            f"Arrêt après {arguments.arret_apres} refus passagers d'affilée (LinkedIn bloque "
            f"peut-être) : {bilan.restantes} Offres restent à lire."
        )
        return 2
    return 0


@dataclass
class _Bilan:
    mises_en_file: int = 0
    y_attendaient: int = 0
    passagers: int = 0
    definitifs: int = 0
    restantes: int = 0
    """Les Offres pas encore lues à l'arrêt de la commande ; zéro si elle est allée au bout."""


async def _rattraper(
    engine: Engine, lot: Lot, pages: PagesLinkedIn, file: App, horloge: Horloge, arret_apres: int
) -> _Bilan:
    """Lit la page de chaque Offre du lot, une à la fois (le délai sépare les requêtes) ; seule
    celle qui a obtenu son texte est mise en file. Après `arret_apres` refus passagers d'affilée
    (un succès ou un refus définitif remet le compte à zéro), elle s'arrête."""
    bilan = _Bilan()
    d_affilee = 0
    async with file.open_async():
        for rang, offre_id in enumerate(lot.offres):
            if d_affilee >= arret_apres:
                bilan.restantes = len(lot.offres) - rang
                break
            with Session(engine) as session:
                apparition = apparition_a_lire(session.get_one(OffreCanonique, offre_id))
                url = apparition.url if apparition else None
            if url is None:
                continue
            try:
                lu = await pages.lire(url)
            except LectureLinkedInRefusee as refus:
                if refus.definitif:
                    with Session(engine) as session, session.begin():
                        noter_lecture_echouee(
                            session.get_one(OffreCanonique, offre_id),
                            url,
                            horloge.maintenant().astimezone(UTC),
                        )
                    bilan.definitifs += 1
                    d_affilee = 0
                else:
                    bilan.passagers += 1
                    d_affilee += 1
                continue
            d_affilee = 0
            with Session(engine) as session, session.begin():
                appliquer_texte_linkedin(session.get_one(OffreCanonique, offre_id), url, lu)
            if await mettre_en_file_adequation(file, offre_id, reevaluer=True) is None:
                bilan.y_attendaient += 1
            else:
                bilan.mises_en_file += 1
    return bilan


if __name__ == "__main__":
    raise SystemExit(main())
