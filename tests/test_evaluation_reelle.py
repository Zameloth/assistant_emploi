"""La campagne sur le vrai golden set (#69) : `pytest -m eval`, à la main.

Exclue de la CI (`-m "not tex and not eval"`) et ignorée sans `LLM_MODE=reel` explicite dans
l'environnement : elle appelle un vrai LLM (payant) et lit le vrai golden set par le service
Dépôt. `make eval` en est la forme ordinaire ; ce test sert à la lancer sous pytest, dans un
environnement où `DEPOT_API_URL` est joignable.
"""

import os

import pytest

from assistant_emploi.evaluation.campagne_matching import main

pytestmark = pytest.mark.eval


@pytest.mark.skipif(
    os.environ.get("LLM_MODE") != "reel", reason="LLM_MODE=reel absent : appels payants"
)
def test_la_campagne_passe_le_vrai_golden_set_et_imprime_le_rapport(capsys):
    assert main([]) == 0
    assert "Rappel sur go" in capsys.readouterr().out
