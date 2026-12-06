"""La vue Envoi d'un Dossier « prête » (#63) : ce qu'il faut pour le soumettre, puis « Je l'ai
envoyé », qui passe la Candidature à « envoyée » par le service Dépôt (ADR 0001)."""

import datetime as dt
from typing import Annotated

from pydantic import BaseModel, StringConstraints
from sqlalchemy.orm import Session

from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.depot.compilation import DocumentCompile, nom_de_pdf
from assistant_emploi.depot.fichiers import Envoi
from assistant_emploi.depot.port import Depot
from assistant_emploi.suivi.cache import inscrire
from assistant_emploi.suivi.etats import EtatCandidature

NOMS_DES_SOURCES = {
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "smartrecruiters": "SmartRecruiters",
    "workable": "Workable",
    "teamtailor": "Teamtailor",
    "recruitee": "Recruitee",
    "workday": "Workday",
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
}
"""Le nom d'affichage de chaque Source que `analyser_url` reconnaît, comme Théo l'écrit dans
`suivi.yaml`."""


DOCUMENTS: tuple[DocumentCompile, ...] = ("cv", "lettre")


class PdfDEnvoi(BaseModel):
    """Un PDF copié dans le dossier de la Candidature à « prête », à joindre."""

    document: DocumentCompile
    nom: str
    """Son nom de fichier, celui qu'il garde en pièce jointe (`CV <nom>.pdf`)."""


class DossierDEnvoi(BaseModel):
    dossier: str
    etat: EtatCandidature
    entreprise: str
    intitule: str
    url: str | None
    """Le lien de candidature de l'Offre, à ouvrir."""
    source_proposee: str
    """La Source pré-remplie de « Je l'ai envoyé » : l'ATS du lien s'il est reconnu, sinon la
    Source où l'Offre a été trouvée."""
    pdfs: list[PdfDEnvoi]


def lire_envoi(depot: Depot, dossier: str) -> DossierDEnvoi:
    """Lève `CandidatureInconnue`."""
    suivi = depot.suivi(dossier)
    url = str(suivi.offre.url) if suivi.offre.url else None
    reference = analyser_url(url) if url else None
    nom = depot.coordonnees().nom
    return DossierDEnvoi(
        dossier=dossier,
        etat=suivi.etat,
        entreprise=suivi.offre.entreprise,
        intitule=suivi.offre.intitule,
        url=url,
        source_proposee=(
            NOMS_DES_SOURCES.get(reference.source, reference.source)
            if reference
            else suivi.offre.source
        ),
        pdfs=[
            PdfDEnvoi(document=document, nom=nom_de_pdf(document, nom))
            for document in DOCUMENTS
            if depot.pdf_du_dossier(dossier, document) is not None
        ],
    )


def pdf_d_envoi(depot: Depot, dossier: str, document: DocumentCompile) -> tuple[str, bytes] | None:
    """Le nom et le contenu du PDF copié à « prête », ou `None` s'il n'y est pas. Lève
    `CandidatureInconnue`."""
    contenu = depot.pdf_du_dossier(dossier, document)
    if contenu is None:
        return None
    return nom_de_pdf(document, depot.coordonnees().nom), contenu


class JeLAiEnvoye(BaseModel):
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    """La Source par laquelle Théo a soumis le Dossier (pré-remplie par `source_proposee`)."""


def marquer_envoyee(
    session: Session, depot: Depot, dossier: str, source: str, jour: dt.date
) -> None:
    """« Je l'ai envoyé » : le Dépôt passe la Candidature à « envoyée » avec la date, la Source
    et la Variante CV, et le cache des Candidatures suit aussitôt. Lève les erreurs d'écriture
    du Dépôt (`EcritureRefusee` hors de « prête »). L'appelant valide la session."""
    depot.marquer_envoyee(dossier, Envoi(date=jour, source=source))
    inscrire(session, dossier, depot.suivi(dossier))
