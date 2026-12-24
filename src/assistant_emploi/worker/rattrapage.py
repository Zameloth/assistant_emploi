"""Les rattrapages d'Adéquation, rejoués depuis l'état de la base.

Les Offres collectées restées sans Adéquation : le polling et la lecture des alertes commitent
leurs Offres nouvelles, puis mettent leur Adéquation en file ; un travail interrompu entre les deux
(délai dépassé, worker tué, file indisponible) les laisse sans Adéquation. Chacun rejoue ce
rattrapage à son début.

Les Offres jugées sur un extrait d'alerte dont le texte complet est arrivé depuis (#112) : la
tâche nocturne `reevaluation_extraits` remet leur réévaluation en file, sous un plafond.
"""

import asyncio

from procrastinate import App
from sqlalchemy import Engine, exists, or_, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.models import Apparition, EtatEntrepriseCible, OffreCanonique
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.suivi.models import CandidatureEnCache, OffreTriee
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


def offres_jugees_sur_un_extrait(engine: Engine) -> list[int]:
    """Les Offres dont la dernière Adéquation terminée a été faite sur un extrait d'alerte
    (`texte_complet` faux, et une Apparition à texte partiel) et dont le texte retenu est devenu
    complet depuis (#112), les plus récentes d'abord (date de première vue, puis identifiant).

    Une Offre sans extrait, jugée sur son seul résumé, n'en est pas : ni les Offres d'avant #109
    (hors périmètre), ni les Offres d'alerte LinkedIn, que reprend leur propre rattrapage (#105).
    Un extrait ne devient jamais complet sur place : l'ATS et la page LinkedIn posent leur texte
    sur leur propre Apparition.

    Une Offre du golden set n'en est jamais, ni une Offre décidée dans le Tri (« plus tard » mis à
    part) ou qui a sa Candidature : la nouvelle Adéquation ne la remettrait pas dans la pile.

    Rejouée depuis l'état de la base, sans rien noter : une Offre dont le texte complet a été
    posé, mais dont la réévaluation n'a pas été mise en file (ou s'est arrêtée), y reste ; elle
    en sort dès qu'une Adéquation terminée a vu son texte complet."""
    with Session(engine) as session:
        terminees = session.execute(
            select(Adequation.offre_id, Adequation.texte_complet)
            .where(Adequation.etape == "terminee")
            .order_by(Adequation.evaluee_le, Adequation.id)
        )
        derniere = {offre_id: complet for offre_id, complet in terminees}  # la dernière l'emporte
        jugees_sur_un_extrait = [o for o, complet in derniere.items() if complet is False]
        offres = session.scalars(
            select(OffreCanonique)
            .where(
                OffreCanonique.id.in_(jugees_sur_un_extrait),
                # Le golden set (Candidatures passées, aveugle, tirage) garde l'Adéquation que
                # l'utilisateur labellise.
                ~exists().where(OffreGolden.offre_id == OffreCanonique.id),
                # Décidée dans le Tri, ou déjà en Candidature : la réévaluer ne servirait à rien.
                ~exists().where(
                    OffreTriee.offre_id == OffreCanonique.id, OffreTriee.decision != "plus_tard"
                ),
                ~exists().where(CandidatureEnCache.offre_id == OffreCanonique.id),
            )
            .order_by(OffreCanonique.creee_le.desc(), OffreCanonique.id.desc())
        )
        return [
            offre.id
            for offre in offres
            if (texte := offre.texte_de_l_offre) is not None
            and not texte.partiel
            and any(a.texte_partiel and (a.texte or "").strip() for a in offre.apparitions)
        ]


async def remettre_en_file_les_offres_jugees_sur_un_extrait(
    app: App, engine: Engine, *, plafond: int
) -> int:
    """Met en file la réévaluation (`reevaluer=True` : une nouvelle Adéquation à côté de
    l'ancienne, sans notification) des `plafond` premières Offres jugées sur un extrait ; les
    autres attendent le passage suivant. Renvoie le nombre de travaux mis en file : une Offre
    dont la réévaluation attend déjà n'en ajoute pas.

    Aucune notification, même pour une Offre qui n'a jamais été présentée (jugée « passer » sur
    l'extrait) : le Digest suivant l'annonce si elle entre dans la pile."""
    mises_en_file = 0
    offres = await asyncio.to_thread(offres_jugees_sur_un_extrait, engine)
    for offre_id in offres[:plafond]:
        if await mettre_en_file_adequation(app, offre_id, reevaluer=True) is not None:
            mises_en_file += 1
    return mises_en_file
