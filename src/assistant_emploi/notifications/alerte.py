"""L'Alerte immédiate : la notification d'une Offre dont l'Adéquation dépasse le seuil élevé.

Usage, dans le worker, une fois l'Adéquation complète enregistrée :

    envoyer_alerte_immediate(session, push, offre_id, horloge=horloge)

Titre : score · intitulé · entreprise. Corps : le lieu, le contrat et la première justification.
Un tap ouvre `/offres/:id`. Le pipeline d'Adéquation décide du seuil (`alerte_immediate`) ; ici,
on n'envoie que si l'Adéquation terminée le marque, et une seule fois (`alerte_envoyee_le`).
"""

from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import AdequationLue, derniere_adequation
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.port import Notification, Push
from assistant_emploi.notifications.service import ResultatEnvoi, envoyer_a_tous


def envoyer_alerte_immediate(
    session: Session, push: Push, offre_id: int, *, horloge: Horloge
) -> ResultatEnvoi | None:
    """Envoie l'Alerte de l'Offre ; `None` si son Adéquation terminée n'est pas marquée, ou si
    l'Alerte est déjà partie. L'Alerte n'est notée envoyée que si un appareil l'a reçue : une
    reprise du travail la renvoie sinon. L'appelant commite."""
    adequation = derniere_adequation(session, offre_id)
    if adequation is None or adequation.etape != "terminee" or not adequation.alerte_immediate:
        return None
    ligne = session.get_one(Adequation, adequation.id)
    if ligne.alerte_envoyee_le is not None:
        return None
    offre = session.get_one(OffreCanonique, offre_id)
    resultat = envoyer_a_tous(
        session,
        push,
        Notification(
            titre=f"{adequation.score:.0f} · {offre.titre} · {offre.entreprise}",
            corps=_corps(offre, adequation),
            url=f"/offres/{offre_id}",
            urgence="high",
        ),
        maintenant=horloge.maintenant(),
    )
    if resultat.envoyees:
        ligne.alerte_envoyee_le = horloge.maintenant()
    return resultat


def _corps(offre: OffreCanonique, adequation: AdequationLue) -> str:
    assert adequation.complete is not None
    contrat = adequation.champs.contrat or "contrat inconnu"
    justification = adequation.complete.criteres[0].justification
    return f"{offre.ville} · {contrat} · {justification}"
