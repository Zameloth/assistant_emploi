"""Une Offre fictive et son Adéquation, enregistrées sans LLM : pour les tests et l'e2e réel.

Les entreprises passées ici doivent être inventées (ADR 0004).
"""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation, EtapeAdequation
from assistant_emploi.adequation.score import Verdict
from assistant_emploi.collecte.service import enregistrer_offre

_CRITERE_STACK = {
    "critere": "stack",
    "appreciation": "colle",
    "justification": "Python et SQL au quotidien.",
    "citations_offre": ["Python, SQL"],
    "citations_fiches_projet": [],
}


def evaluer_offre_fictive(
    session: Session,
    entreprise: str,
    *,
    verdict: Verdict = "postuler",
    score: float = 72.0,
    alerte: bool = False,
    eliminee: bool = False,
    eliminee_par_critere: bool = False,
    texte_complet: bool = True,
    etape: EtapeAdequation = "terminee",
    texte: str | None = "Nous cherchons un ingénieur data. Python, SQL.",
    condition: str | None = None,
    evaluee_le: datetime = datetime(2026, 12, 2, 8, tzinfo=UTC),
    url: str | None = None,
) -> int:
    """Enregistre l'Offre (rattachée par son URL, `https://example.com/<entreprise>/1` par
    défaut, si elle existe déjà) et lui ajoute une Adéquation ; renvoie l'identifiant de l'Offre.

    `eliminee` : écartée au Pré-tri ; `eliminee_par_critere` : écartée par un Critère éliminatoire
    à l'Adéquation complète ; `texte_complet=False` : évaluée sur son seul résumé.
    `etape="pre_tri_fait"` : Adéquation complète à faire.
    """
    offre = enregistrer_offre(
        session,
        source="Welcome to the Jungle",
        entreprise=entreprise,
        titre="Ingénieur data",
        ville="Paris",
        url=url or f"https://example.com/{entreprise.lower()}/1",
        texte=texte,
        vue_le=datetime(2026, 12, 1, tzinfo=UTC),
    ).offre
    complete = not eliminee and etape == "terminee"
    session.add(
        Adequation(
            offre_id=offre.id,
            evaluee_le=evaluee_le,
            etape="terminee" if eliminee else etape,
            version_prompt_pre_tri="pre_tri.v1",
            modele_pre_tri="factice",
            estimation=60,
            champs={"titre": "Ingénieur data"},
            eliminations=[{"critere": "contrat", "motif": "stage"}]
            if eliminee or eliminee_par_critere
            else [],
            etape_elimination="pre_tri"
            if eliminee
            else "texte_complet"
            if eliminee_par_critere
            else None,
            version_prompt="adequation_complete.v1" if complete else None,
            modele="factice" if complete else None,
            texte_complet=texte_complet if complete else None,
            langue="fr" if complete else None,
            criteres=[_CRITERE_STACK] if complete else None,
            verdict=verdict if complete else None,
            condition=condition if complete else None,
            synthese=f"Un poste de data chez {entreprise}." if complete else None,
            score=score if complete else None,
            drapeau_incoherence=False if complete else None,
            citations_introuvables=[] if complete else None,
            alerte_immediate=alerte,
        )
    )
    session.flush()
    return offre.id
