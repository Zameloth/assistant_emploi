from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Engine, Integer, Numeric, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from assistant_emploi.config import Effort
from assistant_emploi.db import Base
from assistant_emploi.horloge import PARIS, Horloge, HorlogeReelle
from assistant_emploi.llm.ports import Appel, Etage

COUT = Numeric(12, 6)
"""Coût en dollars, au micro-dollar près."""


class AppelLLM(Base):
    """Un appel à un modèle : étage, tâche (nom du prompt), version du prompt, modèle et coût."""

    __tablename__ = "appels_llm"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    horodatage: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    jour: Mapped[date] = mapped_column(Date, index=True)
    etage: Mapped[str] = mapped_column(String(32))
    tache: Mapped[str] = mapped_column(String(128))
    version_prompt: Mapped[str] = mapped_column(String(32))
    modele: Mapped[str] = mapped_column(String(256))
    cout: Mapped[Decimal | None] = mapped_column(COUT)
    """Tel que renvoyé par OpenRouter ; vide quand le fournisseur n'en donne pas (rejeu…)."""
    latence_ms: Mapped[int | None] = mapped_column(Integer)
    """Durée de l'appel au modèle, en millisecondes."""
    offre_id: Mapped[int | None] = mapped_column(Integer, index=True)
    """L'Offre pour laquelle l'appel a été fait, pour le coût par Offre. Sans clé étrangère :
    le journal des coûts survit à l'Offre."""
    effort: Mapped[Effort | None] = mapped_column(String(16))
    """Effort de raisonnement envoyé (`low`, `medium`, `high`) ; vide : aucun n'a été demandé
    (avant #104). Un modèle sans raisonnement l'ignore, il est noté quand même."""
    tokens_entree: Mapped[int | None] = mapped_column(Integer)
    """Tokens d'entrée au total, cache lu et écrit compris : ne pas les y ajouter."""
    tokens_sortie: Mapped[int | None] = mapped_column(Integer)
    """Raisonnement compris : il est facturé comme de la sortie."""
    tokens_raisonnement: Mapped[int | None] = mapped_column(Integer)
    tokens_cache_lus: Mapped[int | None] = mapped_column(Integer)
    """Tokens d'entrée relus depuis le cache du préfixe (~0,1× du prix d'entrée)."""
    tokens_cache_ecrits: Mapped[int | None] = mapped_column(Integer)
    """Tokens d'entrée écrits dans le cache, quand le fournisseur le dit."""


@dataclass(frozen=True)
class Tokens:
    """Ce qu'un appel a consommé, tel que le fournisseur le déclare."""

    entree: int
    """Cache lu et écrit compris."""
    sortie: int
    raisonnement: int
    cache_lus: int
    cache_ecrits: int


@dataclass(frozen=True)
class TotalJournalier:
    jour: date
    etage: Etage
    cout: Decimal
    appels: int
    appels_sans_cout: int = 0
    """Appels dont le coût est inconnu, non comptés dans `cout` (rejeu de cassette…)."""


@dataclass(frozen=True)
class AppelJournalise:
    etage: Etage
    tache: str
    version_prompt: str
    modele: str
    cout: Decimal | None
    latence_ms: int | None
    effort: Effort | None = None
    tokens_entree: int | None = None
    tokens_sortie: int | None = None
    tokens_raisonnement: int | None = None
    tokens_cache_lus: int | None = None
    tokens_cache_ecrits: int | None = None


class JournalCouts:
    """Enregistre le coût de chaque appel LLM dans Postgres, par étage et par tâche.

    Le jour d'un appel est celui d'Europe/Paris. Les méthodes sont synchrones : depuis du code
    asynchrone, les appeler via `asyncio.to_thread`.
    """

    def __init__(self, engine: Engine, horloge: Horloge | None = None):
        self._engine = engine
        self._horloge = horloge or HorlogeReelle()

    def enregistrer(
        self,
        appel: Appel,
        cout: Decimal | None,
        *,
        latence_ms: int | None = None,
        offre_id: int | None = None,
        tokens: Tokens | None = None,
    ) -> None:
        instant = self._horloge.maintenant()
        with Session(self._engine) as session, session.begin():
            session.add(
                AppelLLM(
                    horodatage=instant,
                    jour=instant.astimezone(PARIS).date(),
                    etage=str(appel.etage),
                    tache=appel.tache,
                    version_prompt=appel.version_prompt,
                    modele=appel.modele,
                    cout=cout,
                    latence_ms=latence_ms,
                    offre_id=offre_id,
                    effort=appel.effort,
                    tokens_entree=tokens and tokens.entree,
                    tokens_sortie=tokens and tokens.sortie,
                    tokens_raisonnement=tokens and tokens.raisonnement,
                    tokens_cache_lus=tokens and tokens.cache_lus,
                    tokens_cache_ecrits=tokens and tokens.cache_ecrits,
                )
            )

    def appels_de_l_offre(self, offre_id: int) -> list[AppelJournalise]:
        """Les appels faits pour une Offre, dans l'ordre : de quoi en calculer le coût."""
        with Session(self._engine) as session:
            lignes = session.scalars(
                select(AppelLLM).where(AppelLLM.offre_id == offre_id).order_by(AppelLLM.id)
            )
            return [
                AppelJournalise(
                    etage=Etage(ligne.etage),
                    tache=ligne.tache,
                    version_prompt=ligne.version_prompt,
                    modele=ligne.modele,
                    cout=ligne.cout,
                    latence_ms=ligne.latence_ms,
                    effort=ligne.effort,
                    tokens_entree=ligne.tokens_entree,
                    tokens_sortie=ligne.tokens_sortie,
                    tokens_raisonnement=ligne.tokens_raisonnement,
                    tokens_cache_lus=ligne.tokens_cache_lus,
                    tokens_cache_ecrits=ligne.tokens_cache_ecrits,
                )
                for ligne in lignes
            ]

    def totaux_par_etage_et_jour(self) -> list[TotalJournalier]:
        requete = (
            select(
                AppelLLM.jour,
                AppelLLM.etage,
                func.coalesce(func.sum(AppelLLM.cout), Decimal(0), type_=COUT),
                func.count(),
                func.count() - func.count(AppelLLM.cout),
            )
            .group_by(AppelLLM.jour, AppelLLM.etage)
            .order_by(AppelLLM.jour, AppelLLM.etage)
        )
        with Session(self._engine) as session:
            return [
                TotalJournalier(jour, Etage(etage), Decimal(cout or 0), appels, sans_cout)
                for jour, etage, cout, appels, sans_cout in session.execute(requete)
            ]


def cout_par_etage(session: Session) -> dict[str, Decimal]:
    """La dépense en dollars depuis le premier appel, par étage ; zéro pour un étage sans appel.
    Un appel au coût inconnu ne compte pas."""
    lignes = session.execute(
        select(AppelLLM.etage, func.sum(AppelLLM.cout, type_=COUT)).group_by(AppelLLM.etage)
    )
    couts = {str(etage): Decimal(0) for etage in Etage}
    couts.update((etage, cout or Decimal(0)) for etage, cout in lignes)
    return couts
