"""Les messages relevés et le curseur de la Relève, par dossier."""

from datetime import datetime
from typing import Literal

from sqlalchemy import JSON, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from assistant_emploi.db import Base

StatutMessage = Literal[
    "a_traiter", "en_attente_de_lecture", "lu", "sans_lecteur", "en_erreur", "envoye", "ecarte"
]
"""`a_traiter` : reçu en boîte de réception, pour la détection des transitions ;
`en_attente_de_lecture` : email d'alerte, que la lecture des alertes n'a pas encore lu ; à la
fin de sa lecture, `lu` (ses Offres sont enregistrées), `sans_lecteur` (expéditeur sans lecteur)
ou `en_erreur` (le lecteur a échoué, ou n'a reconnu aucune carte d'Offre) ;
`envoye` : dossier Envoyés ; `ecarte` : écarté par le filtre, sans corps conservé."""

RattachePar = Literal["regle", "llm"]
ClasseEmail = Literal[
    "refus", "entretien", "reponse", "accuse_reception", "profil_transmis", "autre"
]
EcartDetection = Literal["anterieur_au_premier_passage", "classement_en_echec"]
"""Pourquoi la détection a clos un message sans le lire : il datait d'avant son premier passage
(il n'est jamais montré), ou son classement a échoué `ESSAIS_MAX` fois (il reste visible, sans
suite)."""


class MessageReleve(Base):
    __tablename__ = "message_releve"
    __table_args__ = (
        UniqueConstraint("dossier", "uidvalidity", "uid", name="uq_message_releve_uid"),
        Index("ix_message_releve_a_detecter", "statut", "traite_le"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dossier: Mapped[str] = mapped_column(String)
    uidvalidity: Mapped[int] = mapped_column(Integer)
    uid: Mapped[int] = mapped_column(Integer)
    message_id: Mapped[str | None] = mapped_column(String)
    empreinte: Mapped[str] = mapped_column(String(64), index=True)
    """Identité stable du message d'une UIDVALIDITY à l'autre (voir `MessageBrut`)."""
    expediteur: Mapped[str] = mapped_column(String)
    destinataires: Mapped[list[str]] = mapped_column(JSON)
    objet: Mapped[str] = mapped_column(Text)
    recu_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    corps: Mapped[str | None] = mapped_column(Text)
    corps_html: Mapped[str | None] = mapped_column(Text)
    """Le HTML, pour les liens que le texte omet (lecture des alertes)."""
    anomalie: Mapped[str | None] = mapped_column(String)
    """Ce qui n'a pas pu être lu correctement ; le message est stocké quand même."""
    statut: Mapped[StatutMessage] = mapped_column(String)
    motif_ecart: Mapped[str | None] = mapped_column(String)
    releve_le: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    traite_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand la détection des transitions l'a lue ; un message traité n'est jamais relu."""
    dossier_rattache: Mapped[str | None] = mapped_column(String)
    """La Candidature à laquelle le message est rattaché ; `None` après traitement : le message
    n'est rattaché à aucune."""
    rattache_par: Mapped[RattachePar | None] = mapped_column(String)
    classe: Mapped[ClasseEmail | None] = mapped_column(String)
    """Ce que le classement a reconnu dans un message reçu ; `None` pour un message envoyé."""
    echecs_detection: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    """Les échecs du classement du message ; à `ESSAIS_MAX`, il est laissé sans suite."""
    ecart_detection: Mapped[EcartDetection | None] = mapped_column(String)
    lu_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Quand la lecture des alertes a lu l'email d'alerte (`lu`, `sans_lecteur` ou `en_erreur`)."""
    echec_lecture_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """La première erreur de lecture de l'email d'alerte, gardée même s'il est lu ensuite : ce que
    compte le SLO « lecture des alertes »."""
    source_lecture: Mapped[str | None] = mapped_column(String)
    """La Source du lecteur de l'email d'alerte ; vide sans lecteur, sauf si une lecture a échoué
    avant que le lecteur ne soit retiré."""
    offres_vues: Mapped[int | None] = mapped_column(Integer)
    """Les Offres que l'email d'alerte montrait, une fois lu."""
    offres_nouvelles: Mapped[int | None] = mapped_column(Integer)
    """Parmi elles, celles que l'assistant ne connaissait pas (Offres canoniques créées)."""
    cartes_ignorees: Mapped[int | None] = mapped_column(Integer)
    """Les cartes de l'email lu que le lecteur a ignorées, faute de titre ou de référence ; vide
    aussi pour un email lu avant que leur nombre soit gardé."""
    erreur_lecture: Mapped[str | None] = mapped_column(Text)
    """Pourquoi la lecture est `en_erreur` ; vide sinon."""


class CurseurReleve(Base):
    """Le dernier UID relevé d'un dossier, valable pour l'UIDVALIDITY notée."""

    __tablename__ = "curseur_releve"

    dossier: Mapped[str] = mapped_column(String, primary_key=True)
    uidvalidity: Mapped[int] = mapped_column(Integer)
    dernier_uid: Mapped[int] = mapped_column(Integer)
