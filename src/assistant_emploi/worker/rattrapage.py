"""Les rattrapages d'Adéquation, rejoués depuis l'état de la base.

Les Offres collectées restées sans Adéquation : le polling et la lecture des alertes commitent
leurs Offres nouvelles, puis mettent leur Adéquation en file ; un travail interrompu entre les deux
(délai dépassé, worker tué, file indisponible) les laisse sans Adéquation. Chacun rejoue ce
rattrapage à son début.

Les Offres jugées sur un extrait d'alerte dont le texte complet est arrivé depuis (#112), et celles
jugées sans aucun texte que l'ATS de leur Entreprise cible a complétées depuis (#151) : la
tâche nocturne `reevaluation_extraits` remet leur réévaluation en file, sous un plafond.
"""

import asyncio
from datetime import datetime

from procrastinate import App
from sqlalchemy import Engine, exists, or_, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.linkedin_texte import SOURCE as LINKEDIN
from assistant_emploi.collecte.models import Apparition, EtatEntrepriseCible, OffreCanonique
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import en_utc
from assistant_emploi.suivi.tri import reevaluable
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


def _jugee_sur_un_extrait(offre: OffreCanonique, complet: bool | None) -> bool:
    return complet is False and any(
        a.texte_partiel and (a.texte or "").strip() for a in offre.apparitions
    )


def _est_offre_d_alerte_linkedin(offre: OffreCanonique) -> bool:
    """Une Offre d'alerte LinkedIn, laissée à son propre rattrapage (#105)."""
    return any(a.source == LINKEDIN and a.message_releve_id is not None for a in offre.apparitions)


def _completee_par_l_ats(offre: OffreCanonique, complet: bool | None) -> bool:
    """Jugée sans texte complet, l'Offre a maintenant celui de son ATS (#151) : cette Adéquation
    l'aurait lu s'il avait été là. L'ATS se reconnaît à la clé de l'Offre, pas à l'URL de
    l'Apparition, qui peut mener au site de l'entreprise."""
    if complet is not False or offre.cle_ats is None or _est_offre_d_alerte_linkedin(offre):
        return False
    ats = offre.cle_ats.split(":", 1)[0]
    return any(
        a.source == ats and not a.texte_partiel and (a.texte or "").strip()
        for a in offre.apparitions
    )


def _lue_depuis(offre: OffreCanonique, evaluee_le: datetime) -> bool:
    """L'utilisateur a lu la page de l'Offre après cette Adéquation (#128), hors Offres d'alerte
    LinkedIn."""
    if _est_offre_d_alerte_linkedin(offre):
        return False
    return any(
        a.texte_lu_le is not None and en_utc(a.texte_lu_le) > en_utc(evaluee_le)
        for a in offre.apparitions
    )


def offres_jugees_sur_un_extrait(engine: Engine) -> list[int]:
    """Les Offres dont le texte retenu est devenu complet depuis leur dernière Adéquation terminée
    (#112), les plus récentes d'abord (date de première vue, puis identifiant) : celle-ci a été
    faite sur un extrait d'alerte (`texte_complet` faux, et une Apparition à texte partiel), sans
    aucun texte alors que l'ATS a donné le sien depuis (#151), ou avant que l'utilisateur lise la
    page par « Lire cette Offre » (#128), qui peut remplacer l'extrait sur place.

    Une autre Offre jugée sur son seul résumé n'en est pas, ni une Offre éliminée au Pré-tri, ni
    une Offre d'alerte LinkedIn jugée sans texte, laissée à son propre rattrapage (#105). Limite
    connue : celui-ci ne reprend que les textes lus sur une page, pas celui que le polling de
    l'ATS apporte à une Offre d'alerte LinkedIn.

    Seules les Offres `reevaluable` en sont : ni golden set, ni décidée, ni en Candidature.

    Rejouée depuis l'état de la base, sans rien noter : une Offre dont le texte complet a été
    posé, mais dont la réévaluation n'a pas été mise en file (ou s'est arrêtée), y reste ; elle
    en sort dès qu'une Adéquation terminée a vu son texte complet."""
    with Session(engine) as session:
        terminees = session.execute(
            select(Adequation.offre_id, Adequation.evaluee_le, Adequation.texte_complet)
            .where(Adequation.etape == "terminee")
            .order_by(Adequation.evaluee_le, Adequation.id)
        )
        # La dernière l'emporte.
        derniere = {offre_id: (debut, complet) for offre_id, debut, complet in terminees}
        sans_texte_complet = [o for o, (_, complet) in derniere.items() if complet is not True]
        offres = session.scalars(
            select(OffreCanonique)
            .where(OffreCanonique.id.in_(sans_texte_complet), reevaluable())
            .order_by(OffreCanonique.creee_le.desc(), OffreCanonique.id.desc())
        )
        return [
            offre.id
            for offre in offres
            if (texte := offre.texte_de_l_offre) is not None
            and not texte.partiel
            and (
                _jugee_sur_un_extrait(offre, derniere[offre.id][1])
                or _completee_par_l_ats(offre, derniere[offre.id][1])
                or _lue_depuis(offre, derniere[offre.id][0])
            )
        ]


async def remettre_en_file_les_offres_jugees_sur_un_extrait(
    app: App, engine: Engine, *, plafond: int
) -> int:
    """Met en file la réévaluation (`reevaluer=True` : une nouvelle Adéquation à côté de
    l'ancienne, sans notification) des `plafond` premières Offres de
    `offres_jugees_sur_un_extrait` ; les autres attendent le passage suivant. Renvoie le nombre
    de travaux mis en file : une Offre dont la réévaluation attend déjà n'en ajoute pas.

    Aucune notification, même pour une Offre qui n'a jamais été présentée (jugée « passer » sans
    son texte complet) : le Digest suivant l'annonce si elle entre dans la pile."""
    mises_en_file = 0
    offres = await asyncio.to_thread(offres_jugees_sur_un_extrait, engine)
    for offre_id in offres[:plafond]:
        if await mettre_en_file_adequation(app, offre_id, reevaluer=True) is not None:
            mises_en_file += 1
    return mises_en_file
