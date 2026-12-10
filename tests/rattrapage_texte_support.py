"""Ce que les tests du rattrapage du texte des Offres LinkedIn partagent : l'Offre d'alerte,
son Adéquation, le golden set et les pages LinkedIn factices (aucune requête réelle)."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.linkedin_texte import LectureLinkedInRefusee, TexteLinkedIn
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.models import MessageReleve

LE_9_DECEMBRE = datetime(2026, 12, 9, 9, 0, tzinfo=PARIS)


def message_d_alerte(session: Session) -> int:
    message = MessageReleve(
        dossier="Folders/Alertes", uidvalidity=1, uid=session.scalar(
            select(func.count()).select_from(MessageReleve)) + 1,
        empreinte="e", expediteur="jobalerts-noreply@linkedin.com", destinataires=[],
        objet="Alerte", recu_le=LE_9_DECEMBRE, statut="lu", releve_le=LE_9_DECEMBRE,
    )  # fmt: skip
    session.add(message)
    session.flush()
    return message.id


def offre_d_alerte(
    engine, numero: int, *, source="linkedin", alerte=True, texte_complet=False, etape="terminee",
    etape_elimination=None, texte=None, echouee=False, lu_le=None,
    vue_le=datetime(2026, 12, 2, tzinfo=UTC),
) -> int:  # fmt: skip
    """Une Offre vue par `source`, avec une Adéquation sauf si `etape` est `None`."""
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session,
            source=source,
            vue_le=vue_le,
            entreprise=f"Entreprise {numero}",
            titre="Data Scientist junior (H/F)",
            url=f"https://www.{source}.com/comm/jobs/view/40000000{numero:02d}/",
            texte=texte,
        ).offre
        if echouee:
            offre.apparitions[0].lecture_texte_echouee_le = LE_9_DECEMBRE
        if lu_le:
            offre.apparitions[0].texte_lu_le = lu_le
        if alerte:
            offre.apparitions[0].message_releve_id = message_d_alerte(session)
        if etape is not None:
            session.add(
                Adequation(
                    offre_id=offre.id,
                    evaluee_le=datetime(2026, 12, 3, tzinfo=UTC),
                    etape=etape,
                    version_prompt_pre_tri="v1",
                    modele_pre_tri="faux",
                    estimation=80,
                    champs={},
                    eliminations=[],
                    etape_elimination=etape_elimination,
                    texte_complet=texte_complet,
                    alerte_immediate=False,
                )
            )
        return offre.id


def au_golden_set(engine, offre_id: int, origine="candidature") -> None:
    with Session(engine) as session, session.begin():
        ajouter_a_labelliser(
            session, offre_id, f"g_{offre_id}", HorlogeReglable(LE_9_DECEMBRE), origine=origine
        )


class PagesFactices:
    """Le port `PagesLinkedIn`, sans réseau : un texte par défaut, ou le refus donné par Offre."""

    def __init__(self, refus: dict[str, LectureLinkedInRefusee] | None = None) -> None:
        self.refus = refus or {}
        self.urls: list[str] = []

    async def lire(self, url: str) -> TexteLinkedIn:
        self.urls.append(url)
        for fin, erreur in self.refus.items():
            if url.endswith(fin):
                raise erreur
        return TexteLinkedIn("Le texte lu sur la page.")
