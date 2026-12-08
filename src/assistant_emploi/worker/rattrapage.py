"""Le rattrapage des Offres collectées restées sans Adéquation.

Le polling et la lecture des alertes commitent leurs Offres nouvelles, puis mettent leur
Adéquation en file : un travail interrompu entre les deux (délai dépassé, worker tué, file
indisponible) les laisse sans Adéquation. Chacun rejoue ce rattrapage à son début.
"""

import asyncio

from procrastinate import App
from sqlalchemy import Engine, exists, or_, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.models import Apparition, EtatEntrepriseCible, OffreCanonique
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.travaux import mettre_en_file_adequation


def offres_collectees_sans_adequation(engine: Engine) -> list[int]:
    """Les Offres du board d'une Entreprise cible suivie ou d'un email d'alerte qui n'ont encore
    aucune Adéquation et que la collecte n'a pas écartées, hors golden set des Candidatures
    passées. Une Offre collée à la main n'en est pas : la saisie met elle-même son Adéquation en
    file."""
    with Session(engine) as session:
        cles = list(session.scalars(select(EtatEntrepriseCible.cle)))
        du_polling = [OffreCanonique.cle_ats.startswith(f"{cle}:", autoescape=True) for cle in cles]
        d_une_alerte = exists().where(
            Apparition.offre_id == OffreCanonique.id,
            Apparition.message_releve_id.is_not(None),
        )
        return list(
            session.scalars(
                select(OffreCanonique.id)
                .where(
                    or_(*du_polling, d_une_alerte),
                    ~exists().where(Adequation.offre_id == OffreCanonique.id),
                    # Le golden set des Candidatures passées les garde sans Adéquation exprès : à
                    # l'aveugle. Une Offre d'alerte, elle, a besoin de la sienne pour entrer au Tri.
                    ~exists().where(
                        OffreGolden.offre_id == OffreCanonique.id,
                        OffreGolden.origine == "candidature",
                    ),
                    OffreCanonique.ecartee_du_pre_tri.is_(None),
                )
                .order_by(OffreCanonique.id)
            )
        )


async def remettre_en_file_sans_adequation(app: App, engine: Engine) -> None:
    """Remet en file l'Adéquation des Offres collectées restées sans elle."""
    for offre_id in await asyncio.to_thread(offres_collectees_sans_adequation, engine):
        await mettre_en_file_adequation(app, offre_id)
