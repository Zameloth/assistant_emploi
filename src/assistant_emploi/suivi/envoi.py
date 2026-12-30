"""La vue Envoi d'un Dossier « prête » (#63) : ce qu'il faut pour le soumettre, puis « Je l'ai
envoyé », qui passe la Candidature à « envoyée » par le service Dépôt (ADR 0001)."""

import datetime as dt
from typing import Annotated

from pydantic import BaseModel, StringConstraints
from sqlalchemy.orm import Session

from assistant_emploi.depot.fichiers import Envoi
from assistant_emploi.depot.port import Depot, PdfAJoindre
from assistant_emploi.redaction.champs_usuels import ChampsUsuels, champs_usuels
from assistant_emploi.redaction.formulaire import lettre_en_texte_de
from assistant_emploi.redaction.models import DossierEnBase
from assistant_emploi.suivi.cache import inscrire
from assistant_emploi.suivi.etats import EtatCandidature
from assistant_emploi.suivi.models import CandidatureEnCache

SANS_DOSSIER_EN_BASE = (
    "Questions, Réponses et prétentions indisponibles : l'assistant n'a pas de Dossier de "
    "candidature pour cette Candidature (importée, ou préparée hors de l'assistant)."
)


class VueEnvoi(BaseModel):
    """Ce qu'il faut pour soumettre le Dossier, dans l'ordre de la vue Envoi."""

    dossier: str
    etat: EtatCandidature
    entreprise: str
    intitule: str
    url: str | None
    """Le lien de candidature de l'Offre, à ouvrir."""
    offre_id: int | None
    """L'Offre dont l'ouverture est à noter (#152) ; `None` si la Candidature n'en a pas en base."""
    pdfs: list[PdfAJoindre]
    champs_usuels: ChampsUsuels
    lettre_en_texte: str | None
    """`None` tant que la lettre n'est pas écrite."""
    questions_indisponibles: str | None
    """Pourquoi les Questions de formulaire, leurs Réponses et les prétentions (lues en base,
    par l'API du formulaire) manquent ; `None` quand elles sont disponibles."""
    source_suggeree: str
    """La Source pré-remplie de « Je l'ai envoyé » : la Source de la Candidature."""


def lire_envoi(session: Session, depot: Depot, dossier: str) -> VueEnvoi:
    """Lève `CandidatureInconnue`. Les champs usuels et la lettre ne viennent que du Dépôt :
    ils restent là pour une Candidature sans Dossier en base."""
    suivi = depot.suivi(dossier)
    coordonnees = depot.coordonnees()
    ligne = session.get(CandidatureEnCache, dossier)
    return VueEnvoi(
        dossier=dossier,
        etat=suivi.etat,
        entreprise=suivi.offre.entreprise,
        intitule=suivi.offre.intitule,
        url=str(suivi.offre.url) if suivi.offre.url else None,
        offre_id=ligne.offre_id if ligne else None,
        pdfs=depot.pdfs_du_dossier(dossier),
        champs_usuels=champs_usuels(coordonnees, depot.attentes()),
        lettre_en_texte=lettre_en_texte_de(depot, dossier, coordonnees),
        questions_indisponibles=(
            None if session.get(DossierEnBase, dossier) is not None else SANS_DOSSIER_EN_BASE
        ),
        source_suggeree=suivi.offre.source,
    )


class JeLAiEnvoye(BaseModel):
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    """La Source par laquelle l'utilisateur a soumis le Dossier (pré-remplie par
    `source_suggeree`)."""


def marquer_envoyee(
    session: Session, depot: Depot, dossier: str, source: str, jour: dt.date
) -> None:
    """« Je l'ai envoyé » : le Dépôt passe la Candidature à « envoyée » avec la date, la Source
    et la Variante CV, et le cache des Candidatures suit aussitôt. Lève les erreurs d'écriture
    du Dépôt (`EcritureRefusee` hors de « prête »). L'appelant valide la session."""
    depot.marquer_envoyee(dossier, Envoi(date=jour, source=source))
    inscrire(session, dossier, depot.suivi(dossier))
