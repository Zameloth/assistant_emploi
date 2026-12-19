"""Les commandes lancées à la main (`python -m …`) chargent tous les modèles SQLAlchemy.

La suite de tests importe tous les modèles : une commande qui n'en importe qu'une partie y passe,
puis plante en prod à sa première écriture (clé étrangère vers une table jamais chargée, comme
`apparition.message_releve_id` → `message_releve`). Chaque commande est donc importée seule, dans
un interpréteur neuf.
"""

import subprocess
import sys

import pytest

COMMANDES = [
    "assistant_emploi.collecte.alertes.rattrapage_texte",
    "assistant_emploi.collecte.alertes.__main__",
    "assistant_emploi.collecte.sites_carriere.__main__",
    "assistant_emploi.evaluation.tirage",
    "assistant_emploi.evaluation.importer",
    "assistant_emploi.evaluation.campagne_matching",
    "assistant_emploi.suivi.import_candidatures",
]

_VERIFICATION = """
import importlib, sys
importlib.import_module(sys.argv[1])
from sqlalchemy.orm import configure_mappers
from assistant_emploi.db import Base
configure_mappers()
for table in Base.metadata.sorted_tables:
    for cle in table.foreign_keys:
        cle.column  # lève NoReferencedTableError si la table cible n'est pas chargée
"""


@pytest.mark.parametrize("module", COMMANDES)
def test_une_commande_charge_toutes_les_tables_de_ses_cles_etrangeres(module: str) -> None:
    resultat = subprocess.run(
        [sys.executable, "-c", _VERIFICATION, module], capture_output=True, text=True
    )
    assert resultat.returncode == 0, resultat.stderr[-2000:]
