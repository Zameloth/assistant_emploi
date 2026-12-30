"""Commande ponctuelle de rattrapage du texte des Offres d'alerte LinkedIn (#105).

    python -m assistant_emploi.collecte.alertes.rattrapage_texte [--dry-run]

Avant #105, une Offre d'alerte LinkedIn n'avait aucun texte : son Pré-tri et son Adéquation se sont
faits sur son seul résumé. La commande lit d'abord la page de chacune de ces Offres (les plus
récentes en premier : les anciennes en refus passager persistant n'affament pas les nouvelles ;
le golden set n'a plus de priorité), **sans LLM**, directement dans son processus et non par la
file : elle
pose le texte lu sur l'Apparition, puis met en file la réévaluation de cette seule Offre
(`reevaluer=True`, qui enregistre une nouvelle Adéquation à côté de l'ancienne). Une Offre dont la
lecture échoue ne met rien en file et ne paie aucune Adéquation : un refus passager (429, 999,
5xx, réseau, page servie sans description : peut-être un défi anti-robot) la laisse reprenable au
passage suivant, un refus définitif (404, 410, redirection vers la page de connexion) la marque et
elle n'est plus reprise. Une Offre réellement sans description est donc relue à chaque passage,
sans LLM. Après 5 refus passagers d'affilée (`--arret-apres N`), la commande s'arrête, dit combien
d'Offres restent à lire (celles refusées en passager comprises) et sort avec le code 2, même si
l'arrêt tombe sur la dernière Offre ; un succès ou un refus définitif remet le compte à
zéro. Y compris pour une Offre éliminée au Pré-tri : sans cela, la présence du texte trahirait
l'étape d'une Offre à l'aveugle (#103).

Le délai de `LINKEDIN_DELAI_LECTURES` (30 s) sépare deux requêtes : le rattrapage de N Offres dure
au moins N x 30 s, et une lecture qui se replie sur `/jobs/view` en prend le double. Lire dans la
commande évite d'occuper la file `default`, que procrastinate sert avec une concurrence de 1 :
seules les réévaluations y passent, une à la fois, et elles ne relisent rien (le texte est
posé). La tâche nocturne (plus bas), elle, lit dans cette file : le passage bloque alors les
autres travaux de 15 à 30 minutes, de nuit. À surveiller malgré tout : une réévaluation (Pré-tri
et Adéquation, plusieurs dizaines de secondes de LLM) retarde les autres travaux de la file.

Le lot est rejoué depuis l'état de la base à chaque passage, donc idempotent et reprenable après
un plantage : une Offre dont le texte a été posé (`texte_lu_le`) après le début de sa dernière
Adéquation terminée, sans que celle-ci l'ait vu, est remise en file sans relecture ; elle sort du
lot dès que sa réévaluation commence. Si un travail ordinaire de la même Offre attend déjà (même
verrou de file `adequation:<id>`), la mise en file est refusée : la commande le signale (« déjà en
file, à reprendre au prochain passage ») et l'Offre reste du lot jusqu'à sa réévaluation. Une
Offre éliminée au Pré-tri qui a lu son texte avant son Pré-tri n'en est pas : son Adéquation est
postérieure à la lecture. Une Offre d'alerte à l'aveugle le reste : sa réévaluation n'envoie aucune
notification, et son Adéquation ne s'affiche qu'après le Label.

La tâche planifiée `rattrapage_linkedin` (#106, `worker/planification.py`) appelle le même
`rattraper` la nuit, sur un lot plafonné (`Lot.plafonne`), et réussit sans rien faire si
`LINKEDIN_LECTURE` est faux. Elle échoue, donc sans heartbeat, si elle s'arrête après N refus
passagers d'affilée sans avoir lu une seule page ce soir-là ; un arrêt après au moins une lecture
est un succès. `--dry-run` n'affiche que des effectifs : il ne lit rien et n'écrit rien, ni en base
ni en file. La commande refuse de tourner si `LINKEDIN_LECTURE` est faux.
"""

import argparse
import asyncio
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from procrastinate import App
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi import models  # noqa: F401  (toutes les tables : commande lancée seule)
from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.linkedin_texte import (
    SOURCE,
    LectureLinkedInRefusee,
    PagesLinkedIn,
    PagesLinkedInHttp,
    TexteLinkedIn,
    apparition_a_lire,
    appliquer_texte_linkedin,
    noter_lecture_echouee,
)
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.evaluation.alerte_aveugle import a_l_aveugle
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import Horloge, HorlogeReelle, en_utc
from assistant_emploi.travaux import job_queue_depuis_url, mettre_en_file_adequation

ARRET_APRES_REFUS_PASSAGERS = 5
"""Le nombre de refus passagers d'affilée après lequel le rattrapage s'arrête (la commande et la
tâche nocturne)."""


@dataclass(frozen=True)
class Lot:
    a_lire: list[int]
    """Les Offres d'alerte LinkedIn évaluées sans aucun texte, sans échec définitif : leur page
    est à lire. Les plus récentes d'abord (voir `offres_a_rattraper`)."""
    a_remettre: list[int]
    """Les Offres dont le texte a été posé après le début de leur dernière Adéquation terminée,
    sans que celle-ci l'ait vu : à remettre en file sans relecture (la commande a pu planter entre
    la pose et la mise en file, ou un travail ordinaire attendait avec le même verrou)."""
    nb_golden: int
    nb_aveugle: int
    nb_en_echec: int
    """Les Offres sans texte dont la lecture a déjà été refusée pour de bon : non reprises."""
    nb_hors_plafond: int = 0
    """Les Offres à lire que `plafonne` a laissées au passage suivant."""

    @property
    def total(self) -> int:
        return len(self.a_lire) + len(self.a_remettre)

    def plafonne(self, plafond: int) -> "Lot":
        """Au plus `plafond` Offres à lire (les premières : les plus récentes) ; les
        autres restent du lot au passage suivant. Celles à remettre en file ne lisent rien : elles
        ne comptent pas."""
        return replace(
            self,
            a_lire=self.a_lire[:plafond],
            nb_hors_plafond=self.nb_hors_plafond + max(0, len(self.a_lire) - plafond),
        )


def offres_a_rattraper(engine: Engine) -> Lot:
    """Le lot du rattrapage, rejoué de façon idempotente à chaque passage depuis l'état de la
    base, les plus récentes d'abord (date de première vue de l'Offre, `creee_le`, puis identifiant,
    décroissants : sans cela, des Offres anciennes en refus passager persistant, en tête chaque
    nuit, affameraient les nouvelles ; le golden set n'a plus de priorité) : les Offres d'alerte
    LinkedIn évaluées sans aucun texte (éliminées au Pré-tri comprises)
    dont aucune lecture n'a été refusée pour de bon, et celles dont le texte, lu depuis, n'a pas
    été vu par leur dernière Adéquation terminée. Une Offre éliminée au Pré-tri qui a lu son texte
    avant son Pré-tri n'est pas du second groupe : son Adéquation est postérieure à la lecture."""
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
        terminees = session.execute(
            select(Adequation.offre_id, Adequation.evaluee_le, Adequation.texte_complet)
            .where(Adequation.etape == "terminee")
            .order_by(Adequation.evaluee_le, Adequation.id)
        )
        derniere = {offre_id: (debut, complet) for offre_id, debut, complet in terminees}
        # Un extrait d'alerte (texte partiel) n'est pas un texte : seule la page le remplace.
        avec_texte = {
            a.offre_id for a in apparitions if (a.texte or "").strip() and not a.texte_partiel
        }
        essayees = {a.offre_id for a in apparitions if a.lecture_texte_echouee_le is not None}
        sans_texte = {a.offre_id for a in apparitions} & derniere.keys() - avec_texte
        lues_apres = {
            a.offre_id
            for a in apparitions
            if a.texte_lu_le is not None
            and a.offre_id in derniere
            and derniere[a.offre_id][1] is not True  # évaluée sur son texte : rien à refaire
            and en_utc(a.texte_lu_le) > en_utc(derniere[a.offre_id][0])
        }
        a_lire = sans_texte - essayees - lues_apres
        tous = list(a_lire | lues_apres)
        creees = {
            offre_id: creee_le
            for offre_id, creee_le in session.execute(
                select(OffreCanonique.id, OffreCanonique.creee_le).where(
                    OffreCanonique.id.in_(tous)
                )
            )
        }
        du_golden = set(
            session.scalars(select(OffreGolden.offre_id).where(OffreGolden.offre_id.in_(tous)))
        )
        aveugles = a_l_aveugle(session, tous)

    def plus_recentes_d_abord(ids: set[int]) -> list[int]:
        return sorted(ids, key=lambda offre_id: (en_utc(creees[offre_id]), offre_id), reverse=True)

    return Lot(
        plus_recentes_d_abord(a_lire),
        plus_recentes_d_abord(lues_apres),
        nb_golden=len(du_golden),
        nb_aveugle=len(aveugles),
        nb_en_echec=len(sans_texte & essayees),
    )


def _offres(nombre: int) -> str:
    return f"{nombre} Offre{'s' if nombre > 1 else ''}"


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
        f"{_offres(lot.nb_en_echec)} déjà en échec définitif, "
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
        f"{_offres(len(lot.a_lire))} à lire et {_offres(len(lot.a_remettre))} à remettre en file "
        f"(texte déjà lu), d'alerte LinkedIn évaluées sans texte (dont {lot.nb_golden} du golden "
        f"set, {lot.nb_aveugle} à l'aveugle). {en_echec}".strip()
    )
    if arguments.dry_run:
        print("Dry-run : rien n'est lu ni mis en file.")
        return 0
    pages = pages or PagesLinkedInHttp.pour_linkedin(delai=reglages.linkedin_delai_lectures)
    file = job_queue or job_queue_depuis_url(reglages.database_url)

    async def passer() -> Bilan:
        async with file.open_async():  # la commande ouvre sa file ; le worker passe la sienne
            return await rattraper(
                engine, lot, pages, file, horloge or HorlogeReelle(), arguments.arret_apres
            )

    bilan = asyncio.run(passer())
    print(
        f"{_offres(bilan.mises_en_file)} mises en file pour réévaluation, "
        f"{bilan.deja_en_file} déjà en file, à reprendre au prochain passage ; "
        f"{bilan.passagers} refus passagers (reprenables), {bilan.definitifs} refus définitifs "
        f"(marquées)."
    )
    if bilan.arrete:
        print(
            f"Arrêt après {arguments.arret_apres} refus passagers d'affilée (LinkedIn bloque "
            f"peut-être) : {_offres(bilan.restantes)} "
            f"{'restent' if bilan.restantes > 1 else 'reste'} à lire."
        )
        return 2
    return 0


@dataclass
class Bilan:
    a_lire: int = 0
    """Les Offres à lire au début du passage, plafond compris (celles qu'il a laissées aussi)."""
    deja_en_echec: int = 0
    """Les Offres sans texte dont la lecture a été refusée pour de bon avant ce passage."""
    lues: int = 0
    """Les Offres dont la page a livré son texte pendant ce passage."""
    mises_en_file: int = 0
    deja_en_file: int = 0
    """Les Offres dont un travail attendait déjà avec le même verrou : elles restent du lot, et
    seront remises en file au prochain passage."""
    passagers: int = 0
    """Les refus passagers de ce passage : les Offres restent reprenables."""
    definitifs: int = 0
    """Les refus définitifs de ce passage : les Offres sont marquées et ne sont plus reprises."""
    arrete: bool = False
    restantes: int = 0
    """Les Offres encore à lire à la fin du passage : celles que le plafond ou l'arrêt ont laissées,
    et celles refusées en passager pendant ce passage."""

    def en_log(self) -> str:
        """Le bilan en `clé=valeur`, pour le journal de la tâche planifiée."""
        return (
            f"a_lire={self.a_lire} deja_en_echec={self.deja_en_echec} lues={self.lues} "
            f"refus_passagers={self.passagers} refus_definitifs={self.definitifs} "
            f"remises_en_file={self.mises_en_file} deja_en_file={self.deja_en_file} "
            f"arret={'oui' if self.arrete else 'non'} restantes={self.restantes}"
        )


async def _remettre_en_file(file: App, offre_id: int, bilan: Bilan) -> None:
    if await mettre_en_file_adequation(file, offre_id, reevaluer=True) is None:
        bilan.deja_en_file += 1
    else:
        bilan.mises_en_file += 1


def _url_a_lire(engine: Engine, offre_id: int) -> str | None:
    with Session(engine) as session:
        offre = session.get(OffreCanonique, offre_id)
        if offre is None:  # absorbée par une fusion (#153) ; de même après la lecture
            return None
        apparition = apparition_a_lire(offre)
        return apparition.url if apparition else None


def _noter_echec_definitif(engine: Engine, offre_id: int, url: str, instant: datetime) -> None:
    with Session(engine) as session, session.begin():
        if (offre := session.get(OffreCanonique, offre_id)) is not None:
            noter_lecture_echouee(offre, url, instant)


def _poser_le_texte(
    engine: Engine, offre_id: int, url: str, lu: TexteLinkedIn, instant: datetime
) -> bool:
    """Faux si l'Offre n'existe plus."""
    with Session(engine) as session, session.begin():
        if (offre := session.get(OffreCanonique, offre_id)) is None:
            return False
        appliquer_texte_linkedin(offre, url, lu, instant)
        return True


async def rattraper(
    engine: Engine, lot: Lot, pages: PagesLinkedIn, file: App, horloge: Horloge, arret_apres: int
) -> Bilan:
    """Remet d'abord en file, sans relecture, les Offres dont le texte est déjà posé ; lit ensuite
    la page de chaque Offre à lire, une à la fois (le délai sépare les requêtes), et ne met en file
    que celle qui a obtenu son texte. Après `arret_apres` refus passagers d'affilée (un succès ou
    un refus définitif remet le compte à zéro), elle s'arrête.

    `file` doit être ouverte par l'appelant : la commande l'ouvre, le worker passe la sienne, et
    la fermer ici fermerait le pool de connexions du worker. La base passe par des fils : la
    boucle du worker est partagée avec procrastinate."""
    bilan = Bilan(a_lire=len(lot.a_lire) + lot.nb_hors_plafond, deja_en_echec=lot.nb_en_echec)
    d_affilee = 0
    ignorees = 0  # texte posé, ou Offre fusionnée, depuis la sélection : plus à lire
    for offre_id in lot.a_remettre:
        await _remettre_en_file(file, offre_id, bilan)
    for offre_id in lot.a_lire:
        url = await asyncio.to_thread(_url_a_lire, engine, offre_id)
        if url is None:
            ignorees += 1
            continue
        try:
            lu = await pages.lire(url)
        except LectureLinkedInRefusee as refus:
            if refus.definitif:
                maintenant = horloge.maintenant().astimezone(UTC)
                await asyncio.to_thread(_noter_echec_definitif, engine, offre_id, url, maintenant)
                bilan.definitifs += 1
                d_affilee = 0
            else:
                bilan.passagers += 1
                d_affilee += 1
                if d_affilee >= arret_apres:
                    bilan.arrete = True
                    break
            continue
        d_affilee = 0
        # Le texte et sa date sont commités avant la mise en file : un plantage entre les deux
        # laisse l'Offre dans `a_remettre`, remise en file au passage suivant sans relecture.
        maintenant = horloge.maintenant().astimezone(UTC)
        if not await asyncio.to_thread(_poser_le_texte, engine, offre_id, url, lu, maintenant):
            ignorees += 1
            continue
        bilan.lues += 1
        await _remettre_en_file(file, offre_id, bilan)
    bilan.restantes = bilan.a_lire - bilan.lues - bilan.definitifs - ignorees
    return bilan


if __name__ == "__main__":
    raise SystemExit(main())
