"""Variante CV, lettre, Réponses, Passe de vérification et Tours de relecture."""

from assistant_emploi.redaction.config import ConfigVerification
from assistant_emploi.redaction.modeles import (
    Citation,
    EntreeVerification,
    OffreVisee,
    TexteLibre,
)
from assistant_emploi.redaction.passe import PasseDeVerification
from assistant_emploi.redaction.rapport import (
    Affirmation,
    Check,
    CheckId,
    CheckStatus,
    Detail,
    RapportPasse,
    RapportVerification,
    StatutAffirmation,
)
from assistant_emploi.redaction.termes import termes_pas_d_experience
from assistant_emploi.redaction.verifications import verifier_redaction

__all__ = [
    "Affirmation",
    "Check",
    "CheckId",
    "CheckStatus",
    "Citation",
    "ConfigVerification",
    "Detail",
    "EntreeVerification",
    "OffreVisee",
    "PasseDeVerification",
    "RapportPasse",
    "RapportVerification",
    "StatutAffirmation",
    "TexteLibre",
    "termes_pas_d_experience",
    "verifier_redaction",
]
