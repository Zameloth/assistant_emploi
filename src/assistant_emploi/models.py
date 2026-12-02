"""Point d'import unique des modèles SQLAlchemy.

Alembic importe ce module pour que `Base.metadata` contienne toutes les tables. Tout nouveau
module de modèles doit être importé ici.
"""

from assistant_emploi.collecte import models as collecte_models
from assistant_emploi.exploitation import heartbeats as exploitation_heartbeats

__all__ = ["collecte_models", "exploitation_heartbeats"]
