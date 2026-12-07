"""L'Alerte immédiate : la notification d'une Offre dont l'Adéquation dépasse le seuil élevé.

Usage, par le travail `alerte_immediate` du worker, une fois l'Adéquation complète enregistrée :

    envoyer_alerte_immediate(session, push, offre_id, horloge=horloge)

Titre : score · intitulé · entreprise. Corps : le lieu, le contrat et la première justification.
Un tap ouvre `/offres/:id`. Une Offre d'alerte tirée pour l'aveugle (#87) n'en déclenche jamais
tant que Théo n'a pas donné son Label : l'envoyer, ou la taire, trahirait son score ; elle est en
tête du Tri dès son arrivée et dans le prochain Digest, sans score.
Le pipeline d'Adéquation décide du seuil (`alerte_immediate`) ; ici,
on n'envoie que si l'Adéquation terminée le marque, et une seule fois (`alerte_envoyee_le`).
"""

from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.pipeline import AdequationLue, derniere_adequation
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.vocabulaire import libelle_contrat
from assistant_emploi.evaluation.alerte_aveugle import est_a_l_aveugle
from assistant_emploi.horloge import Horloge
from assistant_emploi.notifications.libelles import intitule_offre
from assistant_emploi.notifications.port import Notification, Push
from assistant_emploi.notifications.presentation import presenter
from assistant_emploi.notifications.service import ResultatEnvoi, envoyer_a_tous


def envoyer_alerte_immediate(
    session: Session, push: Push, offre_id: int, *, horloge: Horloge
) -> ResultatEnvoi | None:
    """Envoie l'Alerte de l'Offre ; `None` si son Adéquation terminée n'est pas marquée, ou si
    l'Alerte est déjà partie. L'Alerte n'est notée envoyée (et l'Offre présentée) que si un
    appareil l'a reçue : l'appelant s'en sert pour réessayer. L'appelant commite."""
    adequation = derniere_adequation(session, offre_id)
    if adequation is None or not adequation.terminee or not adequation.alerte_immediate:
        return None
    if adequation.alerte_envoyee_le is not None:
        return None
    if est_a_l_aveugle(session, offre_id):
        # Une alerte dirait que le score est haut : l'Offre est déjà en tête du Tri, sans score.
        return None
    # Le verrou de la ligne : deux workers ne l'envoient pas deux fois ; le second relit ensuite.
    ligne = session.get_one(Adequation, adequation.id, with_for_update=True, populate_existing=True)
    if ligne.alerte_envoyee_le is not None:
        return None
    offre = session.get_one(OffreCanonique, offre_id)
    resultat = envoyer_a_tous(
        session,
        push,
        Notification(
            titre=intitule_offre(adequation.score, offre.titre, offre.entreprise),
            corps=_corps(offre, adequation),
            url=f"/offres/{offre_id}",
            urgence="high",
        ),
        maintenant=horloge.maintenant(),
    )
    if resultat.envoyees:
        ligne.alerte_envoyee_le = horloge.maintenant()
        presenter(session, [offre_id], par="alerte", maintenant=horloge.maintenant())
    return resultat


def _corps(offre: OffreCanonique, adequation: AdequationLue) -> str:
    """Le lieu, le contrat et la première justification (absente si l'Adéquation n'a aucun
    critère)."""
    morceaux = [offre.ville, libelle_contrat(adequation.champs.avec_connus(offre.champs).contrat)]
    if adequation.complete and adequation.complete.criteres:
        morceaux.append(adequation.complete.criteres[0].justification)
    return " · ".join(morceaux)
