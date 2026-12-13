"""Le classement d'un email reçu par l'étage `triage` : ce qu'il annonce, et à quelle
Candidature il se rapporte quand les règles de rattachement ne l'ont pas dit."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_ai.settings import ModelSettings

from assistant_emploi.depot.fichiers import TypeEntretien
from assistant_emploi.horloge import PARIS
from assistant_emploi.llm import Etage, Prompt, SocleLLM
from assistant_emploi.messagerie.models import ClasseEmail

PROMPT = Path(__file__).parent / "prompts" / "classement_email.v1.md"
CORPS_MAX = 4_000
"""Caractères du corps transmis au modèle : un long fil est tronqué."""


@dataclass(frozen=True)
class CandidatureVisee:
    """Une Candidature, telle que le modèle la voit."""

    dossier: str
    entreprise: str
    intitule: str


class SortieClassement(BaseModel):
    classe: ClasseEmail
    dossier: str | None = Field(
        default=None, description="Le dossier de la Candidature visée, parmi les possibles."
    )
    date_entretien: datetime | None = None
    type_entretien: TypeEntretien | None = None


@dataclass(frozen=True)
class Classement:
    classe: ClasseEmail
    dossier: str | None
    date_entretien: datetime | None
    type_entretien: TypeEntretien | None


class ClasseurEmail:
    def __init__(self, socle: SocleLLM):
        self._socle = socle
        self._prompt = Prompt.charger(PROMPT)

    async def classer(
        self,
        *,
        recu_le: datetime,
        expediteur: str,
        objet: str,
        corps: str,
        rattachee: CandidatureVisee | None,
        possibles: list[CandidatureVisee],
    ) -> Classement:
        """Classe l'email ; `rattachee` est la Candidature déjà connue par les règles, sinon
        le modèle choisit parmi `possibles`. Un dossier hors des possibles est ignoré."""
        agent = self._socle.agent(
            self._prompt,
            etage=Etage.TRIAGE,
            output_type=SortieClassement,
            model_settings=ModelSettings(temperature=0),
        )
        sortie = (
            await agent.run(_message(recu_le, expediteur, objet, corps, rattachee, possibles))
        ).output
        connus = {c.dossier for c in possibles}
        date = sortie.date_entretien
        if date is not None and date.tzinfo is None:
            date = date.replace(tzinfo=PARIS)
        return Classement(
            classe=sortie.classe,
            dossier=sortie.dossier if rattachee is None and sortie.dossier in connus else None,
            date_entretien=date if sortie.classe == "entretien" else None,
            type_entretien=sortie.type_entretien if sortie.classe == "entretien" else None,
        )


def _ligne(candidature: CandidatureVisee) -> str:
    morceaux = (candidature.dossier, candidature.entreprise, candidature.intitule)
    return " | ".join(m for m in morceaux if m)


def _message(
    recu_le: datetime,
    expediteur: str,
    objet: str,
    corps: str,
    rattachee: CandidatureVisee | None,
    possibles: list[CandidatureVisee],
) -> str:
    if rattachee is not None:
        cible = f"Candidature rattachée : {_ligne(rattachee)}"
    else:
        lignes = "\n".join(f"- {_ligne(c)}" for c in possibles)
        cible = f"Candidatures possibles (dossier | entreprise | intitulé) :\n{lignes}"
    return (
        f"Date du message : {recu_le.astimezone(PARIS).isoformat(timespec='minutes')}\n"
        f"Expéditeur : {expediteur}\n"
        f"Objet : {objet}\n"
        f"{cible}\n\n"
        f"Corps :\n{corps[:CORPS_MAX]}"
    )
