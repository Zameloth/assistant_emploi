"""Point d'import unique des modèles SQLAlchemy.

Alembic importe ce module pour que `Base.metadata` contienne toutes les tables. Tout nouveau
module de modèles doit être importé ici.
"""

from assistant_emploi.adequation import models as adequation_models
from assistant_emploi.collecte import models as collecte_models
from assistant_emploi.evaluation import models as evaluation_models
from assistant_emploi.exploitation import heartbeats as exploitation_heartbeats
from assistant_emploi.llm import couts as llm_couts
from assistant_emploi.messagerie import models as messagerie_models
from assistant_emploi.notifications import models as notifications_models
from assistant_emploi.redaction import models as redaction_models
from assistant_emploi.suivi import models as suivi_models

__all__ = [
    "adequation_models",
    "collecte_models",
    "evaluation_models",
    "exploitation_heartbeats",
    "llm_couts",
    "messagerie_models",
    "notifications_models",
    "redaction_models",
    "suivi_models",
]
